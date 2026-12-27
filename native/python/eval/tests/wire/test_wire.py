import base64
import copy
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from dsi_eval.core.canonical import canonical, digest, loads
from dsi_eval.core.contracts import problems
from dsi_eval.core.errors import ROOT, DsiError
from dsi_eval.wire.__main__ import serve
from dsi_eval.wire.client import call
from dsi_eval.wire.messages import MAX_LINE, REQUEST, is_message, request, response, write

HERE = ROOT / "native/python/eval"
VECTORS = ROOT / "migration/contracts/vectors"
ENV = {"PYTHONPATH": str(HERE), "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin"}
SERVICE = [sys.executable, "-m", "dsi_eval.wire", "serve"]


def vectors(name):
    return loads((VECTORS / f"{name}.v1.json").read_bytes())


def changed(sample, changes):
    """The sample after the changes of a vector: a JSON pointer to the new value, or to `$delete`."""
    value = copy.deepcopy(sample)
    for pointer, new in changes.items():
        if not pointer:
            value = new
            continue
        *path, last = pointer[1:].split("/")
        parent = value
        for part in path:
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        if isinstance(new, dict) and "$delete" in new:
            del parent[last]
        elif isinstance(parent, list):
            parent[int(last) :] = [new]
        else:
            parent[last] = new
    return value


def shell(script):
    good = base64.b64encode(canonical(response(request("echo", 1, deadline_ms=1), 2)).encode() + b"\n").decode()
    return ["/bin/sh", "-c", f"say() {{ echo {good} | base64 -d; }}; cat >/dev/null; {script}"]


class Wire(unittest.TestCase):
    def refused(self, code, act):
        with self.assertRaises(DsiError) as e:
            act()
        self.assertEqual(f"{e.exception.kind}:{e.exception.code}", code)
        self.assertNotIn("SECRET", str(e.exception))

    def test_the_shared_messages(self):
        cases = vectors("messages")["cases"]
        self.assertGreater(len(cases), 15)
        for c in cases:
            self.assertEqual(is_message(c["message"], c["value"]), not c["problems"], c["name"])

    def test_the_shared_contract_problems(self):
        found = vectors("contracts")
        self.assertGreater(len(found["cases"]), 80)
        for c in found["cases"]:
            value = changed(found["samples"][c["contract"]], c["changes"])
            self.assertEqual(problems(c["contract"], value), c["problems"], f"{c['contract']} {c['name']}")

    def test_a_real_process_answers(self):
        ask = lambda command, value, **o: call(SERVICE, command, value, deadline_ms=10_000, env=ENV, **o)  # noqa: E731
        for value in (None, {"wei": str(2**256 - 1)}, "\U0001f600\ue000", [1.5, 0, -1], "x" * 300_000):
            self.assertEqual(ask("echo", value, revision="a" * 40), value)
        self.assertEqual(ask("canonical.digest", {"text": '{"b":1.0,"a":[]}'}), {"canonical": '{"a":[],"b":1}', "digest": digest({"a": [], "b": 1})})
        self.refused("usage:lone_surrogate", lambda: ask("canonical.digest", {"text": '"\\ud800"'}))
        self.refused("refused:not_allowed", lambda: ask("refuse", None))
        self.refused("usage:unknown_command", lambda: ask("score.wallet", {}))
        self.refused("usage:input_form_invalid", lambda: ask("contract.problems", {"contract": "SECRET", "value": 1}))
        self.refused("internal:unexpected", lambda: ask("wait", {"ms": "SECRET"}))

    def test_a_program_that_misbehaves_is_never_believed(self):
        for script, code in [
            ("exit 0", "unavailable:peer_gave_no_answer"), ("say; exit 3", "unavailable:peer_failed"), ("say; say", "usage:answer_repeated"), ("say; printf x", "usage:answer_repeated"),
            ("echo hello", "usage:malformed_json"), ("say | head -c 40", "usage:message_truncated"), ("say | sed s/v1/v2/", "usage:invalid_process_response"),
            ("say | sed 's/\"output\":2/\"output\":3/'", "usage:invalid_process_response"), ("say | sed s/request.one/request.two/", "usage:answer_for_another_request"),
            ("say | sed 's/\"error\":null/\"error\":null,\"note\":1/'", "usage:invalid_process_response"), ("yes ' ' | tr -d '\\n'", "usage:message_too_large"), ("echo SECRET >&2; exit 1", "unavailable:peer_gave_no_answer"),
        ]:  # fmt: skip
            with self.subTest(script):
                self.refused(code, lambda s=script: call(shell(s), "echo", 1, deadline_ms=5000, env=ENV))
        self.assertEqual(call(shell("say"), "echo", 1, deadline_ms=5000, env=ENV), 2)

    def test_the_deadline_ends_the_whole_group(self):
        with tempfile.TemporaryDirectory() as folder:
            mark, start = Path(folder) / "late", time.monotonic()
            self.refused("unavailable:deadline_exceeded", lambda: call(shell(f"(sleep 1; touch {mark}) & sleep 30"), "echo", 1, deadline_ms=200, env=ENV))
            self.refused("unavailable:deadline_exceeded", lambda: call(shell("say; (sleep 30) & exit 0"), "echo", 1, deadline_ms=200, env=ENV))
            self.assertLess(time.monotonic() - start, 1)
            time.sleep(1.2)
            self.assertFalse(mark.exists())

    def test_what_is_wrong_before_the_start(self):
        def ask(argv, command="echo", value=1, deadline_ms=1000, **o):
            return lambda: call(argv, command, value, deadline_ms=deadline_ms, **o)

        self.refused("usage:program_path_not_absolute", ask(["python3"]))
        self.refused("usage:program_path_not_absolute", ask("/bin/true"))
        self.refused("unavailable:peer_not_started", ask(["/not/there"]))
        for o in ({"command": "rm -rf"}, {"deadline_ms": 0}, {"deadline_ms": 10**8}, {"deadline_ms": True}, {"revision": "main"}):
            self.refused("usage:invalid_process_request", ask(["/bin/true"], **o))
        self.refused("usage:lone_surrogate", ask(["/bin/true"], value="\ud800"))
        self.refused("usage:unsafe_integer", ask(["/bin/true"], value=[2**60]))
        self.refused("usage:unsafe_integer", ask(["/bin/true"], value=2.0**60))
        self.refused("usage:message_too_large", ask(["/bin/true"], value="x" * MAX_LINE))

    def test_the_service_stops_at_the_first_message_that_is_no_request(self):
        def run(data, **o):
            out = io.BytesIO()
            serve(io.BytesIO(data), out, **o)
            return out.getvalue()

        one, two = (write(REQUEST, request("echo", 1, deadline_ms=9, identity=i)) for i in ("request.one", "request.two"))
        self.assertEqual(run(b""), b"")
        self.assertEqual(run(one + two).count(b"\n"), 2)
        self.refused("usage:request_repeated", lambda: run(one + one))
        self.refused("usage:message_truncated", lambda: run(one[:-1]))
        self.refused("usage:malformed_json", lambda: run(b"SECRET\n"))
        self.refused("usage:invalid_process_request", lambda: run(one.replace(b"v1", b"v2")))
        self.refused("usage:message_too_large", lambda: run(b"x" * (MAX_LINE + 5)))
        # An output that no message can hold is an error of the program, not a broken line.
        self.assertEqual(loads(run(one, commands={"echo": lambda _: 2**60}))["error"], {"kind": "internal", "code": "unexpected"})

    def test_the_environment_is_not_passed_on(self):
        os.environ["DSI_TEST_SECRET"] = "SECRET"  # noqa: S105
        self.addCleanup(os.environ.pop, "DSI_TEST_SECRET")
        self.assertEqual(call(shell('test -z "$DSI_TEST_SECRET" && say'), "echo", 1, deadline_ms=5000, env=ENV), 2)
