"""A small chain source in Python, a stand-in for `source_answers` in tests. It shares no code with the Rust one.

`fault` names the mistake that a copy makes. The tests show that the comparison notices each of them.
"""

SOURCE = """#!{python}
import json, sys, time
from datetime import datetime
fault = {fault!r}
profiles = {profiles!r}


class No(Exception):
    pass


class Chain:
    def __init__(self, job):
        self.id, self.genesis, self.start = job["network"], job["genesis"], job["start"]
        self.headers, self.logs, self.final, self.head, self.halted = dict(), dict(), None, None, False
        for m in job["messages"]:
            op = m["op"]
            if op == "header":
                self.headers[m["hash"]] = m
            elif op == "logs":
                self.logs[m["block_hash"]] = m["items"]
            elif op == "finalized":
                self.final = m["hash"]
            else:
                self.head = m["hash"]
            line = self.line(self.head) if self.head else []
            self.halted |= bool(self.final and line and line[-1] == "g" and self.final not in line)
        self.by_work = any("work" in h for h in self.headers.values())
        tips = [h for h in self.headers if self.line(h)[-1] == "g"]
        self.known = max(tips, key=lambda h: len(self.line(h)))
        self.whole = self.by_work or self.line(self.head)[-1] == "g"

    def line(self, name):
        out = [name]
        while out[-1] in self.headers:
            out.append(self.headers[out[-1]]["parent"])
        return out

    def canonical(self):
        return [h for h in self.line(self.known) if h != "g"]

    def pin(self, name):
        return dict(number=self.headers[name]["position"], hash=name)

    def answer(self, op, q):
        if self.halted and fault != "answers_after_a_halt":
            raise No("unavailable", "halted:finalized_conflict")
        if op == "identifyNetwork":
            return dict(value=dict(networkId=self.id, genesisHash=self.genesis))
        if op == "getHead":
            if q["tag"] == "finalized" and self.by_work:
                raise No("unsupported", "no_protocol_finality")
            if q["tag"] == "latest" and not self.whole and fault != "an_older_head":
                raise No("unavailable", "head_unresolved")
            at = self.pin(self.final if q["tag"] == "finalized" else self.known)
            return dict(value=at, block=at, finality=q["tag"])
        if op == "getBlock":
            held = {{h["position"]: n for n, h in self.headers.items() if n in self.canonical()}}
            name = q.get("blockHash", held.get(q.get("block")))
            if name not in self.headers:
                raise No("unavailable", "block_not_held")
            if name not in self.canonical() and fault != "a_replaced_block":
                raise No("unavailable", "orphaned" if name[0] == "a" else "not_canonical")
            h, at = self.headers[name], self.pin(name)
            time = int(datetime.fromisoformat(h["effective_at"].replace("Z", "+00:00")).timestamp())
            return dict(value=dict(at, parentHash=h["parent"], timestamp=time), block=at, finality="at_block")
        names = [n for n in reversed(self.canonical()) if q["fromBlock"] <= self.headers[n]["position"] <= q["toBlock"]]
        if self.headers[names[-1]]["position"] != q["toBlock"]:
            raise No("unavailable", "range_end_is_not_a_block" if self.id.startswith("solana") else "block_not_held")
        final = self.headers[self.final]["position"] if self.final else 0
        if not self.whole and q["toBlock"] > final:
            raise No("unavailable", "canonical_head_unresolved")
        if any(n not in self.logs for n in names) and fault != "a_shorter_list":
            raise No("unavailable", "logs_incomplete")
        rows = [dict(self.pin(n), i=i["ordinal"]) for n in names for i in self.logs.get(n, [])]
        value = [dict(blockNumber=r["number"], blockHash=r["hash"], logIndex=r["i"]) for r in rows]
        return dict(value=value[1:] if fault == "one_log_less" else value, block=self.pin(names[-1]), finality="at_block")


def reply(job):
    if job.get("profiles"):
        return profiles
    if fault == "refused":
        return dict(refused="bad_message")
    chain, out = Chain(job), []
    for op, q in job["ask"]:
        try:
            out.append(chain.answer(op, q))
        except No as why:
            code, detail = why.args
            out.append(dict(error=dict(code="gone" if fault == "another_code" else code, detail=detail)))
    return dict(answers=out[1:] if fault == "one_answer_less" else out)


if fault == "hang":
    time.sleep(60)
for number, line in enumerate(sys.stdin):
    if fault == "not_json":
        print("{{")
    elif fault != "one_line_less" or number:
        print(json.dumps(reply(json.loads(line)), separators=(",", ":"), sort_keys=True))
"""
