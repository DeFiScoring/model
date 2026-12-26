"""Calls exported functions of the frozen JavaScript reference, to compare results. Temporary: it goes at cutover (#110).

It needs Node and `npm ci` in the root of the checkout. `available()` is False without them, and a comparison is
then skipped and counted as skipped. The committed vectors under `tests/vectors/` need neither.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from dsi_eval.core.errors import ROOT

# Reads a list of calls, writes a list of results. A result is {"ok": value} or {"error": {name, code, message}}.
# {"$big": "1"} stands for a BigInt in both directions. "then" is a chain of method calls on the result.
_BRIDGE = """
const enc=(v)=>typeof v==='bigint'?{$big:String(v)}:v===undefined?{$undefined:true}:typeof v==='number'&&!Number.isFinite(v)?{$number:String(v)}:v instanceof Map?{$map:[...v].map(enc)}:v instanceof Set?{$set:[...v].map(enc)}:Array.isArray(v)?v.map(enc):v&&typeof v==='object'?(typeof v.toJSON==='function'?v.toJSON():Object.fromEntries(Object.entries(v).filter(([,x])=>typeof x!=='function').map(([k,x])=>[k,enc(x)]))):v;
const dec=(v)=>Array.isArray(v)?v.map(dec):v&&typeof v==='object'?('$big' in v?BigInt(v.$big):'$undefined' in v?undefined:'$number' in v?Number(v.$number):Object.fromEntries(Object.entries(v).map(([k,x])=>[k,dec(x)]))):v;
let text='';for await(const c of process.stdin)text+=c;const out=[];
for(const c of JSON.parse(text)){try{const m=await import(new URL(c.module,'file://'+process.cwd()+'/').href);let v=m[c.export];if(c.args)v=await v(...dec(c.args));for(const[name,args]of c.then??[])v=args?await v[name](...dec(args)):v[name];out.push({ok:enc(v)})}catch(e){out.push({error:{name:e.name,code:e.code??null,message:String(e.message)}})}}
process.stdout.write(JSON.stringify(out));
"""


@lru_cache(maxsize=1)
def available() -> bool:
    return shutil.which("node") is not None and (ROOT / "node_modules").is_dir() and (ROOT / "src" / "lib" / "canonical.mjs").is_file()


def call(calls: Iterable[dict[str, Any]], timeout: float = 120) -> list[dict[str, Any]]:
    """calls: {"module": path from the root, "export": name, "args": [...] or absent for a constant, "then": [[method, args]]}."""
    argv = ["node", "--no-warnings", "--input-type=module", "-e", _BRIDGE]
    run = subprocess.run(argv, input=json.dumps(list(calls)), capture_output=True, text=True, cwd=ROOT, timeout=timeout, check=True)
    return json.loads(run.stdout)


def one(module: str, export: str, *args: Any, then: list[Any] | None = None) -> Any:
    """One call. It raises when the reference raised."""
    result = call([{"module": module, "export": export, "args": list(args), "then": then or []}])[0]
    if "error" in result:
        raise AssertionError(f"the reference raised {result['error']}")
    return result["ok"]
