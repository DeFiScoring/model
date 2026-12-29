"""Lets each reference client call each other one, and lets all of them meet peers that misbehave.

    python3 migration/contracts/interop.py --rust PEER --go PEER

Rust and Go are built programs, because a caller starts a program and not a build. A language that is missing is a failure.
"""

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "clients" / "python"))
from dsi_wire import canonical, digest  # noqa: E402

AMOUNT = str(2**256 - 1)
TRICKY = {"text": '{"b":[1.0,1e-7,0.1],"a":"\\ud83d\\ude80\\u0000","\\ue000":null,"\\ud83d\\ude00":"' + AMOUNT + '"}'}
TRICKY_TEXT = '{"a":"\U0001f680\\u0000","b":[1,1e-7,0.1],"\U0001f600":"' + AMOUNT + '","\ue000":null}'
# command, input, exit code, error or output
CALLS = [
    ("echo", None, 0, None),
    ("echo", {"amount": AMOUNT, "note": "\u2028 \U0001f680", "list": [0, -1, 0.5]}, 0, {"amount": AMOUNT, "note": "\u2028 \U0001f680", "list": [0, -1, 0.5]}),
    ("echo", "x" * 100_000, 0, "x" * 100_000),
    ("canonical.digest", TRICKY, 0, {"canonical": TRICKY_TEXT, "digest": digest(json.loads(TRICKY["text"]))}),
    ("canonical.digest", {"text": '{"a":1,"a":2}'}, 2, "usage:duplicate_name"),
    ("canonical.digest", {"text": "9007199254740993"}, 2, "usage:unsafe_integer"),
    ("canonical.digest", {"text": '"\\ud800"'}, 2, "usage:lone_surrogate"),
    ("canonical.digest", {}, 2, "usage:text_required"),
    ("refuse", None, 3, "refused:not_allowed"),
    ("no.such.command", None, 2, "usage:unknown_command"),
]
GOOD = canonical({"schema": "dsi.process-response.v1", "id": "request.one", "input_digest": digest(1), "output": 2, "output_digest": digest(2), "error": None})
FAULTS = [
    ("no answer", "exit 0", "unavailable:peer_gave_no_answer"),
    ("answer, then exit 3", "say; exit 3", "unavailable:peer_failed"),
    ("two answers", "say; say", "usage:answer_repeated"),
    ("text after the answer", "say; printf x", "usage:answer_repeated"),
    ("not JSON", "echo hello", "usage:malformed_json"),
    ("cut", "say | head -c 40", "usage:message_truncated"),
    ("next version", "say | sed s/v1/v2/", "usage:invalid_process_response"),
    ("changed output", "say | sed 's/\"output\":2/\"output\":3/'", "usage:invalid_process_response"),
    ("another request", "say | sed s/request.one/request.two/", "usage:answer_for_another_request"),
    ("endless line", "yes ' ' | tr -d '\\n'", "usage:message_too_large"),
    ("hangs", "sleep 30", "unavailable:deadline_exceeded"),
    ("child keeps the pipe", "say; (sleep 30) & exit 0", "unavailable:deadline_exceeded"),
]


def request_streams() -> list[tuple[str, bytes, int, bytes, bytes]]:
    """Supply raw frames and independent expected responses without a caller serializing them."""
    def line(value: object) -> bytes:
        # These fixtures contain only ASCII names and integral numbers.
        return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()

    def pair(id: str, amount: str) -> tuple[bytes, bytes]:
        data = {"amount": amount}
        checksum = hashlib.sha256(line(data).removesuffix(b"\n")).hexdigest()
        return (
            line({
                "schema": "dsi.process-request.v1", "id": id, "command": "echo", "revision": None,
                "input": data, "input_digest": checksum, "deadline_ms": 20_000,
            }),
            line({
                "schema": "dsi.process-response.v1", "id": id, "input_digest": checksum,
                "output": data, "output_digest": checksum, "error": None,
            }),
        )

    first, first_answer = pair("request.one", AMOUNT)
    second, second_answer = pair("request.two", "9007199254740993")
    limit = 8 * 1024 * 1024
    at_limit = b" " * (limit - len(second)) + second
    faults = [
        ("duplicate request ID", first, b"request_repeated"),
        ("duplicate member", b'{"a":0,"a":1}\n', b"duplicate_name"),
        ("invalid UTF-8", b'"\xff"\n', b"invalid_utf8"),
        ("unsafe JSON integer", b"9007199254740993\n", b"unsafe_integer"),
        ("truncated frame", second.removesuffix(b"\n"), b"message_truncated"),
        ("next request version", second.replace(b"request.v1", b"request.v2"), b"invalid_process_request"),
        ("changed request input", second.replace(b"9007199254740993", b"9007199254740994"), b"invalid_process_request"),
    ]
    return [
        ("ordered request stream", first + second, 0, first_answer + second_answer, b""),
        *((name, first + fault, 2, first_answer, b"usage:" + code) for name, fault, code in faults),
        ("malformed frame ends stream", first + b"\xff\n" + second, 2, first_answer, b"usage:invalid_utf8"),
        ("request at byte limit", at_limit, 0, second_answer, b""),
        ("request exceeds byte limit", b" " + at_limit, 2, b"", b"usage:message_too_large"),
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", type=Path, required=True)
    parser.add_argument("--go", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=0, help="also measure this number of calls for each pair")
    args = parser.parse_args()
    node = subprocess.run(["node", "-p", "process.execPath"], capture_output=True, text=True, check=True).stdout.strip()
    peers = {
        "rust": [str(args.rust.resolve())],
        "python": [sys.executable, str(HERE / "clients/python/client.py")],
        "go": [str(args.go.resolve())],
        "typescript": [node, str(HERE / "clients/typescript/client.mts")],
    }
    checks = wrong = 0

    def same(name: str, got: object, want: object) -> None:
        nonlocal checks, wrong
        checks += 1
        if got != want:
            wrong += 1
            print(f"differs: {name}: {str(got)[:200]!r}, expected {str(want)[:200]!r}")

    def call(caller: str, command: str, value: object, peer: list[str], deadline: int = 20_000) -> tuple[int, str]:
        argv = [*peers[caller], "call", command, canonical(value), str(deadline), *peer]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        return done.returncode, (done.stderr if done.returncode else done.stdout).strip("\n")

    def check(caller: str) -> None:
        for name, peer in peers.items():
            for command, value, code, want in CALLS:
                expected = (code, want if code else canonical(want))
                same(f"{caller} -> {name} {command}", call(caller, command, value, [*peer, "serve"]), expected)
            same(f"{caller} -> {name} deadline", call(caller, "wait", {"ms": 20_000}, [*peer, "serve"], 1000), (6, "unavailable:deadline_exceeded"))
        for name, script, want in FAULTS:
            text = f"say() {{ echo {base64.b64encode(GOOD.encode() + b'\n').decode()} | base64 -d; }}; cat >/dev/null; {script}"
            exits = {"unavailable": 6, "usage": 2}
            same(f"{caller} -> {name}", call(caller, "echo", 1, ["/bin/sh", "-c", text], 1500), (exits[want.split(":")[0]], want))
        with tempfile.TemporaryDirectory() as folder:
            mark = Path(folder) / "late"
            call(caller, "echo", 1, ["/bin/sh", "-c", f"(sleep 1.5; touch {mark}) & sleep 30"], 300)
            time.sleep(1.8)
            same(f"{caller} stops the process group", mark.exists(), False)
        same(f"{caller} -> no program", call(caller, "echo", 1, ["/not/there"]), (6, "unavailable:peer_not_started"))

    # Each caller only waits for its own programs, so the four of them run at the same time.
    with ThreadPoolExecutor(len(peers)) as pool:
        list(pool.map(check, peers))
    for language, peer in peers.items():
        for name, raw, code, output, error in request_streams():
            done = subprocess.run([*peer, "serve"], input=raw, capture_output=True, timeout=30)
            same(f"{language} serves {name}", (done.returncode, done.stdout, done.stderr.rstrip(b"\n")), (code, output, error))
    # Measured alone, one pair after the other.
    if args.runs:
        for caller in peers:
            for name, peer in peers.items():
                took = []
                for _ in range(args.runs):
                    start = time.perf_counter()
                    call(caller, "echo", 1, [*peer, "serve"])
                    took.append((time.perf_counter() - start) * 1000)
                took.sort()
                print(f"{caller} -> {name}: p50 {took[len(took) // 2]:.1f} ms, p95 {took[int(len(took) * 0.95)]:.1f} ms, start of both programs included")
    print(f"interop: {checks} checks, {wrong} differ")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
