"""Speaks like llama-server or mlx_lm.server and runs no model. A file `mode` beside it selects what goes wrong.

It is copied and started as a program of its own, so it uses the standard library only.
"""

import json
import os
import signal
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = {k: v for k, v in zip(sys.argv, sys.argv[1:], strict=False) if k.startswith("--")}
MODE = open(os.path.join(HERE, "mode")).read() if os.path.exists(os.path.join(HERE, "mode")) else "ok"
ANSWERS = json.loads(open(os.path.join(HERE, "answers.json")).read())
asked, kept = [], []


def note(name, text):
    with open(os.path.join(HERE, name), "a") as f:
        f.write(text + "\n")


def head(c, kind, more=""):
    c.sendall(f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\n{more}Connection: close\r\n\r\n".encode())


def event(c, x):
    c.sendall(b"data: " + (x if isinstance(x, bytes) else json.dumps(x).encode()) + b"\n\n")


def answer(c, body):
    text = body["messages"][-1]["content"]
    note("asked", text[:20].replace("\n", " "))
    asked.append(1)
    if MODE == "hang" or (MODE == "hang-at-double-load" and len(asked) > 9):  # one cold request and eight at the first load
        c.recv(1)  # until the caller hangs up
        return
    if MODE == "crash" and len(asked) > 5:
        os._exit(7)
    if MODE == "grow":
        kept.append(b"x" * 40_000_000)
    head(c, "text/event-stream")
    said = {"model": body["model"], "choices": [{"delta": {"content": ""}}]}
    if text in ANSWERS:
        time.sleep(0.002)
        said["choices"][0]["delta"]["content"] = "not JSON" if MODE == "prose" else json.dumps(ANSWERS[text])
        event(c, said)
    else:
        said["choices"][0]["delta"]["content"] = "one\n"
        for _ in range(500):  # a long answer, until the caller hangs up
            event(c, said)
            time.sleep(0.02)
    event(c, {"model": body["model"], "choices": [{"delta": {}, "finish_reason": "stop"}]})
    event(c, {"model": body["model"], "choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 8}})
    event(c, b"[DONE]")


def props():
    return {
        "build_info": "another" if MODE == "other-build" else "b1-synthetic", "model_path": ARGS["--model"], "chat_template": "{{ synthetic }}",
        "default_generation_settings": {"n_ctx": int(ARGS["--ctx-size"]) // int(ARGS["--parallel"])}, "total_slots": int(ARGS["--parallel"]),
    }


def serve(c):
    try:
        data = b""
        while b"\r\n\r\n" not in data:
            data += c.recv(65536)
        first, _, rest = data.partition(b"\r\n\r\n")
        size = next((int(x.split(b":")[1]) for x in first.split(b"\r\n") if x.lower().startswith(b"content-length:")), 0)
        while len(rest) < size:
            rest += c.recv(65536)
        path = first.split(b" ")[1]
        if path == b"/v1/chat/completions":
            answer(c, json.loads(rest))
        else:
            body = json.dumps(props() if path == b"/props" else {"status": "ok"}).encode()
            head(c, "application/json", f"Content-Length: {len(body)}\r\n")
            c.sendall(body)
    except (OSError, IndexError):
        pass
    finally:
        c.close()


note("pids", str(os.getpid()))
if MODE == "worker" and os.fork() == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    note("pids", str(os.getpid()))
    while True:
        signal.pause()
if MODE == "never-ready":
    signal.pause()
s = socket.socket(socket.AF_INET if "--port" in ARGS else socket.AF_UNIX)
s.bind(("127.0.0.1", int(ARGS["--port"])) if "--port" in ARGS else ARGS["--host"])
s.listen(64)
while True:
    threading.Thread(target=serve, args=(s.accept()[0],), daemon=True).start()
