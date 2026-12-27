"""A stub model runtime with real processes. It is not a model: each token is one of a few fixed words.

The benches look at memory, processor time and signals, so the stub starts a real program for each server. Faults can be
switched on by name, to show that a check sees them.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time

from dsi_eval.core.errors import DsiError

PER_TOKEN = 4
_CHILD = r"""
import json, random, sys, threading, time
lock, stopped, last = threading.Lock(), set(), None
def say(**x):
    with lock:
        sys.stdout.write(json.dumps(x) + "\n"); sys.stdout.flush()
def work(job):
    n, size = job["id"], len(job["content"]) // 4
    if size > job["limit"]:
        return say(id=n, error="context_exceeded")
    end = time.perf_counter() + size * job["read_s"]
    while time.perf_counter() < end:  # reading keeps the processor busy, and a stop comes late, as in a real server
        pass
    draw, text, tokens = random.Random(job["seed"]), "", 0
    value = json.dumps(job["value"]) if job["value"] is not None else None
    wanted = [value[i:i + 3] for i in range(0, len(value), 3)] if value else [draw.choice(["one ", "two ", "three "]) for _ in range(200)]
    for piece in wanted[: job["out"]]:
        if n in stopped:
            return
        text += piece; tokens += 1
        say(id=n, piece=piece)
        time.sleep(0.0005)
    say(id=n, text=text, tokens_in=size, tokens_out=tokens, finish="length" if tokens == job["out"] else "stop")
say(ready=True)
for line in sys.stdin:
    job = json.loads(line)
    if "stop" in job:
        stopped.add(job["stop"])
    else:
        last = job["content"]
        threading.Thread(target=work, args=(job,), daemon=True).start()
"""
VALUES = {"ok": True, "kind": "a", "n": 1, "items": ["x"]}


class _Server:
    def __init__(self, target, faults):
        self.target, self.faults, self.jobs, self.next = target, faults, {}, 0
        started = time.perf_counter()
        self.child = subprocess.Popen([sys.executable, "-I", "-c", _CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.child.stdout.readline()
        self.load_ms = (time.perf_counter() - started) * 1000
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.child.stdout:
            said = json.loads(line)
            job = self.jobs.get(said["id"])
            if job:
                job(said)
        for job in list(self.jobs.values()):
            job({"error": "backend_error"})

    def generate(self, content, *, out, seed, schema, stop, on_text):
        done, said, first, started = threading.Event(), {}, [None], time.perf_counter()
        self.next += 1
        name = self.next

        def hear(message):
            if "piece" in message:
                first[0] = first[0] or (time.perf_counter() - started) * 1000
                if on_text and (not (stop and stop.is_set()) or "late_piece" in self.faults):
                    on_text(message["piece"] if "lost_piece" not in self.faults or message["piece"] != "two " else "")
                return
            said.update(message)
            done.set()

        self.jobs[name] = hear
        value = {k: VALUES[k] for k in schema["properties"]} if schema else None
        if value and ("wrong_schema" in self.faults or ("wrong_once" in self.faults and seed == 3)):
            value["more"] = 1
        limit = self.target["context_tokens"] * (100 if "no_limit" in self.faults else 1)
        job = {"id": name, "content": content, "out": out, "seed": seed, "limit": limit, "value": value, "read_s": self.target.get("read_s", 0)}
        try:
            self.child.stdin.write(json.dumps(job) + "\n")
            self.child.stdin.flush()
        except OSError:
            raise DsiError("unavailable", "backend_unavailable") from None
        while not done.wait(0.002):
            if stop and stop.is_set():
                if "late_piece" in self.faults:
                    time.sleep(0.05)
                self.child.stdin.write(json.dumps({"stop": name}) + "\n")
                self.child.stdin.flush()
                self.jobs.pop(name)
                raise DsiError("failed", "cancelled")
        self.jobs.pop(name)
        if "error" in said:
            raise DsiError("failed", said["error"])
        extra = name if "drifting_counts" in self.faults else 0
        over = 1 if "over_the_limit" in self.faults else 0
        return {**said, "tokens_in": said["tokens_in"] + extra, "tokens_out": said["tokens_out"] + over, "ttft_ms": first[0], "prompt_ms": first[0]}

    def end(self):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait()
        self.child.stdin.close()
        self.reader.join()
        self.child.stdout.close()


class _Lease:
    def __init__(self, owner, model, server):
        self.owner, self.model, self.provider, self.pid, self.released = owner, model, server, server.child.pid, False

    def release(self, *, forget=False):
        if self.released:
            return
        self.released = True
        self.owner.give_back(self.model, forget and "keeps_forgotten" not in self.owner.faults)


class StubSupervisor:
    """The rules that the benches look at, in their simplest form: one server for each model, one memory budget."""

    def __init__(self, models, budget_bytes, max_restarts, memory_of, faults):
        self.models, self.budget, self.max_restarts, self.memory_of, self.faults = {m["model_id"]: m for m in models}, budget_bytes, max_restarts, memory_of, faults
        self.running, self.users, self.starts, self.times, self.failed = {}, {}, [], [], []
        self.count = dict.fromkeys(("loads", "hits", "evictions", "crashes", "refused", "over_reservation", "forgotten"), 0)

    def _reap(self):
        for name, server in list(self.running.items()):
            if server.child.poll() is not None:
                server.end()
                del self.running[name]
                self.count["crashes"] += 1
                self.failed.append(name)

    def _refuse(self, code):
        self.count["refused"] += 1
        raise DsiError("failed", code)

    def acquire(self, model_id):
        self._reap()
        model = self.models[model_id]
        if model_id in self.running:
            self.count["hits"] += 1
        else:
            if self.failed.count(model_id) > self.max_restarts and "restarts_for_ever" not in self.faults:
                self._refuse("backend_unavailable")
            for other in [n for n in self.running if self.models[n]["required_bytes"] + model["required_bytes"] > self.budget]:
                if self.users.get(other) and "evicts_busy" not in self.faults:
                    self._refuse("insufficient_memory")
                self.running.pop(other).end()
                self.count["evictions"] += 1
            server = _Server(model["target"], self.faults)
            self.starts.append((model_id, server.child.pid))
            if self.memory_of and self.memory_of(server.child.pid) > model["required_bytes"] and "ignores_memory" not in self.faults:
                server.end()
                self.count["over_reservation"] += 1
                self._refuse("insufficient_memory")
            self.running[model_id] = server
            self.count["loads"] += 1
            self.times.append((model_id, server.load_ms))
        self.users[model_id] = self.users.get(model_id, 0) + 1
        return _Lease(self, model_id, self.running[model_id])

    def give_back(self, model_id, forget):
        self.users[model_id] -= 1
        if forget and not self.users[model_id] and model_id in self.running:
            server = self.running.pop(model_id)
            if "forgets_without_ending" in self.faults:
                LEFT.append(server)
            else:
                server.end()
            self.count["forgotten"] += 1

    def counts(self):
        self._reap()
        return dict(self.count)

    def load_times(self, model_id):
        return [ms for name, ms in self.times if name == model_id]

    def started(self):
        return list(self.starts)

    def close(self):
        for server in self.running.values():
            if "leaves_a_process" in self.faults:
                LEFT.append(server)
            else:
                server.end()
        self.running = {}


LEFT = []


def end_left():
    """Ends the servers that a fault left behind."""
    while LEFT:
        LEFT.pop().end()


class StubRuntime:
    stub = True

    def __init__(self, *faults):
        self.faults, self.made = frozenset(faults), []

    def supervisor(self, models, *, budget_bytes, max_restarts=3, memory_of=None):
        self.made.append(StubSupervisor(models, budget_bytes, max_restarts, memory_of, self.faults))
        return self.made[-1]


def spec(**over):
    def one(name, **target):
        return {
            "model_id": name,
            "required_bytes": 2 * 10**8,
            "weights_sha256": name[0] * 64,
            "target": {"context_tokens": 2000, "parallel": 4, "read_s": 0.00004, "binary_sha256": "c" * 64, **target},
        }

    models = [one("a-main", socket="/run/a.sock"), one("b-second", socket="/run/b.sock")]
    return {"synthetic": True, "models": models, "contexts": [100, 1500], "concurrency": [1, 2, 8], "repeats": 2, **over}


def kill(pid):
    os.kill(pid, signal.SIGKILL)
