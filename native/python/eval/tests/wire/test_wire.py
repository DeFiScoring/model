import io
import os
import sys
import time
import unittest

from dsi_eval.core.canonical import canonical, digest, loads
from dsi_eval.core.errors import ROOT, DsiError
from dsi_eval.wire import serve
from dsi_eval.wire.client import Process
from dsi_eval.wire.messages import read_request, request

HERE = ROOT / "native/python/eval"
ENV = {"PYTHONPATH": str(HERE), "PYTHONDONTWRITEBYTECODE": "1"}
SAMPLES = loads((HERE / "tests/vectors/contract-samples.v1.json").read_bytes())


def peer(mode, **options):
    return Process([sys.executable, str(HERE / "tests/wire/peer.py"), mode], env=ENV, **options)


class Wire(unittest.TestCase):
    def refused(self, code, act):
        with self.assertRaises(DsiError) as e:
            act()
        self.assertEqual(e.exception.code, code)
        self.assertNotIn("SECRET", str(e.exception))
        return e.exception

    def test_a_real_process_answers(self):
        with Process([sys.executable, "-m", "dsi_eval.wire.serve"], env=ENV) as p:
            for value in (None, {"wei": str(2**256 - 1)}, "\U0001f600\ue000", [1.5, -0.0], "x" * 300_000):
                self.assertEqual(p.ask("canonical.digest", {"value": value}), {"digest": digest(value)})
            self.assertEqual(p.ask("contract.problems", {"contract": "task", "value": SAMPLES["task"]}), {"problems": []})
            self.refused("method_unknown", lambda: p.ask("score.wallet", {}))
            self.refused("input_form_invalid", lambda: p.ask("canonical.digest", {"value": 1, "more": 2}))
            self.assertEqual(p.ask("canonical.digest", {"value": 1}), {"digest": digest(1)}, "a refusal does not end the process")

    def test_an_answer_that_does_not_fit_is_never_read(self):
        for mode, code in {
            "exits": "process_ended", "version": "protocol_version_unknown", "extra_field": "response_fields_unknown", "other_id": "response_to_another_request", "other_input": "input_digest_mismatch", "bad_error": "response_error_malformed", "text": "response_malformed", "endless": "response_too_large",
        }.items():  # fmt: skip
            with self.subTest(mode), peer(mode, max_line_bytes=200_000) as p:
                self.refused(code, lambda p=p: p.ask("echo", {"a": 1}))
        with peer("stderr") as p:
            self.assertEqual(p.ask("echo", {"a": 1}), {"echo": {"a": 1}})

    def test_a_second_answer_is_not_taken_for_the_next_one(self):
        with peer("twice") as p:
            with self.assertRaises(DsiError):
                p.ask("echo", 1)
                p.ask("echo", 2)
            self.refused("process_ended", lambda: p.ask("echo", 3))

    def test_the_deadline_holds_and_ends_the_process(self):
        with peer("sleeps") as p:
            start = time.monotonic()
            self.refused("deadline_exceeded", lambda: p.ask("echo", 1, timeout_ms=200))
            self.assertLess(time.monotonic() - start, 3)
            self.assertIsNotNone(p._child.returncode)
            self.refused("process_ended", lambda: p.ask("echo", 1))

    def test_what_is_wrong_before_the_start(self):
        self.refused("program_path_not_absolute", lambda: Process(["python3"]))
        self.refused("program_path_not_absolute", lambda: Process("/bin/true"))
        self.refused("process_did_not_start", lambda: Process(["/nonexistent/program"]))
        good = request("request.1", "echo", {}, timeout_ms=5)
        for change, code in [
            ({"schema": "dsi.process-call.v1"}, "protocol_version_unknown"), ({"x": 1}, "request_fields_unknown"), ({"id": "Request 1"}, "request_name_invalid"), ({"method": "a b"}, "request_name_invalid"),
            ({"revision": "main"}, "revision_invalid"), ({"timeout_ms": 0}, "deadline_invalid"), ({"timeout_ms": True}, "deadline_invalid"), ({"timeout_ms": 10**7}, "deadline_invalid"), ({"input": {"a": 1}}, "input_digest_mismatch"),
        ]:  # fmt: skip
            self.refused(code, lambda c=change: read_request({**good, **c}))

    def test_the_server_ends_on_a_line_that_is_no_request(self):
        def run(data):
            out = io.BytesIO()
            return serve.serve(io.BytesIO(data), out, max_line_bytes=1000), out.getvalue()

        good = canonical(request("request.1", "canonical.digest", {"value": 1}, timeout_ms=1000)).encode() + b"\n"
        self.assertEqual(run(b""), (0, b""))
        self.assertEqual(run(b"hello\n"), (2, b""))
        self.assertEqual(run(good[:-1]), (2, b""), "a cut line is not a request")
        self.assertEqual(run(b"x" * 5000), (2, b""))
        self.assertEqual(run(b'{"schema":"dsi.process-call.v9"}\n'), (4, b""))
        self.assertEqual(run(good + b'{"schema":"dsi.process-cancel.v0","id":"request.1"}\n' + good)[1].count(b"\n"), 2)

        def broken(_):
            raise ValueError("SECRET")

        out = io.BytesIO()
        serve.serve(io.BytesIO(good), out, {"canonical.digest": broken})
        self.assertEqual(loads(out.getvalue())["error"], {"kind": "internal", "code": "internal"})
        self.assertNotIn(b"SECRET", out.getvalue())

    def test_the_environment_is_not_passed_on(self):
        os.environ["DSI_TEST_SECRET"] = "SECRET"  # noqa: S105
        self.addCleanup(os.environ.pop, "DSI_TEST_SECRET")
        code = "import os,sys;sys.exit(9 if 'DSI_TEST_SECRET' in os.environ else 0)"
        with Process([sys.executable, "-c", code], env=ENV) as p:
            self.assertEqual(p._child.wait(10), 0)
