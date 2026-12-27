"""Connects the benches to the JavaScript assistant, meter and index, to compare the port with them. Temporary (#110).

`revision` runs them as they were at a commit. The model stays in Python: the old code asks for it over a pipe.
"""

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from dsi_eval.core.errors import ROOT
from tests import legacy

_BRIDGE = """
import readline from 'node:readline';
const load=(p)=>import(new URL(p,'file://'+process.cwd()+'/').href),lines=readline.createInterface({input:process.stdin})[Symbol.asyncIterator]();
const say=(x)=>process.stdout.write(JSON.stringify(x)+'\\n'),hear=async()=>{const x=await lines.next();return x.done?null:JSON.parse(x.value)};
const infer=(who)=>async(q)=>{say({model:who,request:{...q,schema:undefined}});return hear()};
const start=await hear(),NOW='2026-06-01T00:00:00.000Z',D=(c)=>c.repeat(64);
const ctx={started_at:NOW,clock:()=>NOW,revision_time:'2026-01-01T00:00:00.000Z',environment:{platform:'linux',runtime:'node',isolation:'none',network:'unverified'}};
const {ask}=await load('src/assistant/ask.mjs');let turn;
const query=(question)=>({question,repo:start.repo,revision:start.revision,release:'none',as_of:null});
if(start.kind==='assistant'){
 const [{buildIndex},{saveIndex},{openSources},{askRouted,checkBackends,developmentRouter}]=await Promise.all(['src/index/index.mjs','src/index/store.mjs','src/assistant/sources.mjs','src/assistant/routed.mjs'].map(load));
 saveIndex(start.home+'/code-index',buildIndex({repo:start.clone,name:start.repo,rev:start.revision}));
 const s=openSources({clone:start.clone,repo:start.repo,revision:start.revision,release:'none',env:{DSI_HOME:start.home},clock:()=>Date.parse(NOW),now:NOW,limit:4});
 const entry=(id,use,family,c)=>({id,use,family,config:{allow_unqualified:true,model_id:'m-'+id,model_digest:D(c),context_tokens:16384,memory_bytes:1e9}});
 const router=developmentRouter(checkBackends([entry('author','author','alpha','a'),entry('challenger','challenger','beta','b')]),'code',NOW);
 turn=async(j)=>{
  if(!j.routed)return ask(query(j.question),{source:s.source,facts:j.with_index?s.facts:null,infer:infer('author'),ctx});
  const r=await askRouted(query(j.question),{source:s.source,facts:s.facts,router,backend_of:(id)=>({model_digest:id==='m-author'?D('a'):D('b'),infer:infer(id==='m-author'?'author':'challenger')}),budget:j.budget,budget_bytes:8e9,at:NOW,ctx});
  return{answer:r.answer,tokens:r.route.used.tokens,reasons:r.route.steps.map((x)=>x.reason??null)};
 };
}else if(start.kind==='evidence'){
 const {createGitEvidence}=await load('src/assistant/evidence.mjs'),source=createGitEvidence({clone:start.clone,repo:start.repo,scope:['config/'],now:NOW});
 turn=(j)=>ask(query(j.question),{source,infer:infer('author'),ctx});
}else{
 const [{openLedger},{createMeter}]=await Promise.all([load('src/telemetry/ledger.mjs'),load('src/telemetry/meter.mjs')]),LARGE={max_tokens:1e12,max_wall_ms:1e12,max_steps:1e9};
 const ledger=openLedger({file:start.file}),meter=createMeter({ledger,pools:{inference:{memory_bytes:1e12,machine:'bench'}},task_budget:LARGE,run_budget:LARGE});
 turn=(j)=>{if(j.settle)return meter.settle(j.settle,{outcome:'completed',...j.use}).ok;const r=meter.reserve({attempt:0,model_id:'m',...j.reserve});return r.ok?r.reservation_id:null};
}
say({ready:true});
for(let j=await hear();j;j=await hear()){try{say({done:await turn(j)??null})}catch(e){say({error:String(e.code??e.message)})}}
"""
REPO = "example/product"


@contextmanager
def sources(revision=None):
    """A folder with the old code: this checkout, or a copy at the commit."""
    if revision is None:
        yield legacy.REPO
        return
    with TemporaryDirectory(prefix="dsi-old-") as folder:
        packed = subprocess.run(["git", "archive", revision, "src", "contracts", "package.json"], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", folder], input=packed, check=True)
        Path(folder, "node_modules").symlink_to(legacy.REPO / "node_modules")
        yield Path(folder)


class Bridge:
    stub = False

    def __init__(self, root, start):
        self.child = subprocess.Popen(
            ["node", "--no-warnings", "--input-type=module", "-e", _BRIDGE], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
        self._say(start)
        self._until({})

    def _say(self, value):
        self.child.stdin.write(json.dumps(value) + "\n")
        self.child.stdin.flush()

    def _until(self, models):
        while True:
            line = self.child.stdout.readline()
            if not line:
                raise AssertionError("the old code ended early")
            said = json.loads(line)
            if "model" in said:
                self._say(models[said["model"]](said["request"]))
            elif "error" in said:
                raise AssertionError(f"the old code raised {said['error']}")
            else:
                return said.get("done")

    def ask(self, question, infer, *, with_index):
        self._say({"question": question, "with_index": with_index})
        return self._until({"author": infer})

    def ask_routed(self, question, *, author, challenger, budget):
        self._say({"question": question, "routed": True, "budget": budget})
        return self._until({"author": author, "challenger": challenger})

    def reserve(self, task_id, **asked):
        self._say({"reserve": {"task_id": task_id, **asked}})
        return self._until({})

    def settle(self, reservation_id, **used):
        self._say({"settle": reservation_id, "use": used})
        return self._until({})

    def close(self):
        self.child.stdin.close()
        self.child.wait(20)
        self.child.stdout.close()


@contextmanager
def _open(root, **start):
    bridge = Bridge(root, start)
    try:
        yield bridge
    finally:
        bridge.close()


def assistant(root=legacy.REPO):
    return lambda place: _open(root, kind="assistant", clone=str(place.clone), home=str(place.home), revision=place.revision, repo=REPO)


def meter(file):
    return _open(legacy.REPO, kind="meter", file=str(file))


@contextmanager
def asker(place):
    with _open(legacy.REPO, kind="evidence", clone=str(place.clone), revision=place.revision, repo=REPO) as bridge:
        yield lambda question, infer: bridge.ask(question, infer, with_index=False)
