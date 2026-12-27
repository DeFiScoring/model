package repair

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const start = 1767225600000 // 2026-01-01T00:00:00Z

func ticking() func() int64 {
	var n atomic.Int64
	return func() int64 { return start + (n.Add(1)-1)*1000 }
}

var (
	lead     = orchestration.Actor{ID: "actor.lead", Role: "lead-orchestrator", Kind: "tool"}
	writer   = orchestration.Actor{ID: "actor.writer", Role: "typescript-cloudflare-engineer", Kind: "model"}
	verifier = orchestration.Actor{ID: "actor.verifier", Role: "test-simulation-engineer", Kind: "tool"}
	security = orchestration.Actor{ID: "actor.security", Role: "security-reviewer", Kind: "tool"}
)

// granting stands for the authority service in tests. It grants each step for exactly the action that it was asked about.
type granting struct {
	bridge.None
	clock func() int64
	token atomic.Int64
	asked atomic.Int64
}

func (g *granting) Halted(context.Context) (bool, error) { return false, nil }

func (g *granting) Open(_ context.Context, o bridge.Opening) (bridge.Session, error) {
	return bridge.Session{Token: "session.one", Actor: o.Actor, Purpose: o.Purpose, Task: o.Task, Epoch: 1}, nil
}
func (g *granting) Check(context.Context, bridge.Grant) error                { return nil }
func (g *granting) Settle(context.Context, bridge.Grant, bridge.Usage) error { return nil }

func (g *granting) Authorize(_ context.Context, a bridge.Action) (bridge.Grant, error) {
	g.asked.Add(1)
	return bridge.Grant{ID: "grant.one", ActionDigest: wire.MustDigest(a), ExpiresAt: g.clock() + 3600_000}, nil
}

func (g *granting) Acquire(_ context.Context, r bridge.LeaseRequest) (bridge.WriteLease, error) {
	return bridge.WriteLease{Session: r.Session, Worktree: r.Worktree, Token: g.token.Add(1), ExpiresAt: g.clock() + r.TTLMS}, nil
}

func (g *granting) Renew(_ context.Context, l bridge.WriteLease, ttl int64) (bridge.WriteLease, error) {
	l.ExpiresAt = g.clock() + ttl
	return l, nil
}
func (g *granting) Accept(context.Context, bridge.WriteLease) error  { return nil }
func (g *granting) Release(context.Context, bridge.WriteLease) error { return nil }

// scripted runs test files with a function.
type scripted func(ctx context.Context, dir, file string) Run

func (f scripted) RunTestFile(ctx context.Context, dir, file string) Run { return f(ctx, dir, file) }
func (f scripted) Environment(context.Context) Environment {
	return Environment{Platform: "linux", Runtime: "scripted", Isolation: "process", Network: "denied"}
}

type repo struct {
	t   testing.TB
	dir string
}

func newRepo(t testing.TB) repo {
	r := repo{t, t.TempDir()}
	r.git("init", "-q", "-b", "main")
	return r
}

func (r repo) git(args ...string) string {
	r.t.Helper()
	c := exec.Command("git", append([]string{"-C", r.dir}, args...)...)
	c.Env = []string{
		"PATH=" + os.Getenv("PATH"), "HOME=/nonexistent", "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null",
		"GIT_AUTHOR_NAME=Synthetic", "GIT_AUTHOR_EMAIL=synthetic@example.invalid", "GIT_AUTHOR_DATE=2026-01-01T00:00:00Z",
		"GIT_COMMITTER_NAME=Synthetic", "GIT_COMMITTER_EMAIL=synthetic@example.invalid", "GIT_COMMITTER_DATE=2026-01-01T00:00:00Z",
	}
	out, err := c.CombinedOutput()
	if err != nil {
		r.t.Fatalf("git %v: %v %s", args, err, out)
	}
	return strings.TrimSpace(string(out))
}

func (r repo) commit(files map[string]string, message string) string {
	r.t.Helper()
	for p, text := range files {
		full := filepath.Join(r.dir, p)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			r.t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(text), 0o644); err != nil {
			r.t.Fatal(err)
		}
	}
	r.git("add", "-A")
	r.git("commit", "-q", "--allow-empty", "--no-verify", "-m", message)
	return r.git("rev-parse", "HEAD")
}

// The product code of the fixture is JavaScript. A synthetic repository whose second commit breaks narrative provenance, next to unrelated changes.
const heading = "import test from \"node:test\";\nimport assert from \"node:assert/strict\";\n"

var goodFiles = map[string]string{
	"src/provenance.mjs": `// Describes where a narrative came from.
export function describeSource(run) {
  const revision = run.revision ?? "unknown";
  return {
    model: run.model,
    revision,
    generated: run.generated === true,
  };
}
`,
	"src/narrative.mjs": `import { describeSource } from "./provenance.mjs";
import { sentence } from "./format.mjs";

export function buildNarrative(run, text) {
  return { text: sentence(text), provenance: describeSource(run) };
}
`,
	"src/format.mjs": `export function sentence(text) {
  const t = text.trim();
  return t.endsWith(".") ? t : t + ".";
}

export function title(text) {
  return text.toUpperCase();
}
`,
	"src/other.mjs": "export const half = (n) => n / 3;\n",
	"test/format.test.mjs": heading + `import { sentence, title } from "../src/format.mjs";
test("ends with a stop", () => assert.equal(sentence(" a "), "a."));
test("title", () => assert.equal(title("a"), "A"));
`,
	"test/other.test.mjs": heading + `import { half } from "../src/other.mjs";
test("half", () => assert.equal(half(4), 2));
`,
	"package.json":             "{ \"name\": \"synthetic\", \"type\": \"module\", \"private\": true }\n",
	".github/workflows/ci.yml": "name: CI\non: push\njobs: {}\n",
}

const regressionTest = heading + `import { buildNarrative } from "../src/narrative.mjs";
test("a narrative names the model that wrote it", () => {
  const { provenance } = buildNarrative({ model: "synthetic-model", provider: "synthetic-provider", revision: "r1", generated: true }, "Text");
  assert.deepEqual(provenance, { model: "synthetic-model", revision: "r1", generated: true });
});
`

var brokenFiles = map[string]string{
	"src/provenance.mjs": strings.Replace(goodFiles["src/provenance.mjs"], "model: run.model", "model: run.provider", 1),
	"src/format.mjs":     strings.Replace(goodFiles["src/format.mjs"], "export function title", "/** Upper case for headings. */\nexport function title", 1),
}

type fixture struct {
	repo
	good, base string
	authority  *granting
	Options
}

func openStore(t testing.TB, o orchestration.Options) *orchestration.Store {
	t.Helper()
	o.Anchor = filepath.Join(t.TempDir(), "anchor.json")
	s, err := orchestration.Open(t.Context(), filepath.Join(t.TempDir(), "t.sqlite"), o)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := s.Close(); err != nil {
			t.Error(err)
		}
	})
	return s
}

func seeded(t testing.TB, tools Toolchain, broken, extra map[string]string) *fixture {
	t.Helper()
	r := newRepo(t)
	if broken == nil {
		broken = brokenFiles
	}
	f := &fixture{repo: r}
	f.good = r.commit(overlay(goodFiles, extra), "good")
	f.base = r.commit(broken, "break provenance")
	clock := ticking()
	f.authority = &granting{clock: clock}
	f.Options = Options{
		Failing: Failing{Repo: gitread.Repo{Dir: r.dir}, Name: "example/narrative", Base: f.base, Good: &f.good, TestFile: "test/narrative.test.mjs", Regression: new(regressionTest)},
		Scope:   orchestration.Scope{Read: []string{"src/", "test/"}, Write: []string{"src/", "test/"}, Exclude: []string{}},
		Budget:  orchestration.Budget{MaxSteps: 5, MaxWallMS: 600000, MaxFiles: 3, MaxChangedLines: 20},
		Store:   openStore(t, orchestration.Options{}), Authority: f.authority, Leases: f.authority, Clock: clock, Tools: tools,
		Actors: Actors{Lead: lead, Writer: writer, Verifier: verifier, Security: security},
	}
	return f
}

func (f *fixture) tree() Tree {
	f.t.Helper()
	tree, err := ReadTree(f.t.Context(), f.Repo, f.base)
	if err != nil {
		f.t.Fatal(err)
	}
	return tree
}

func (f *fixture) limits() Limits { return Limits{"task.sample", f.Name, f.base, f.Scope, f.Budget} }

func (f *fixture) make(changes map[string]string) Patch {
	f.t.Helper()
	all := map[string]*string{}
	for p, text := range changes {
		all[p] = &text
	}
	p, err := MakePatch(f.Name, f.base, f.tree(), all)
	if err != nil {
		f.t.Fatal(err)
	}
	return p
}

func (f *fixture) index() *index.Index {
	f.t.Helper()
	b, err := index.Build(f.t.Context(), f.Repo, index.Options{Name: f.Name, Rev: f.base, Workers: 2})
	if err != nil {
		f.t.Fatal(err)
	}
	return b.Index
}

var sealedDigest = strings.Repeat("a", 64)

func (f *fixture) findings(changes map[string]string) []string {
	f.t.Helper()
	_, found, err := SecurityReview(f.t.Context(), Submission{f.Repo, f.limits(), f.make(changes), sealedDigest}, security, f.Clock)
	if err != nil {
		f.t.Fatal(err)
	}
	return append([]string{}, found...)
}

func mustRepair(t testing.TB, o Options) Report {
	t.Helper()
	r, err := Repair(t.Context(), o)
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func wantCode(t testing.TB, err error, code string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != code {
		t.Errorf("got %v, want %s", err, code)
	}
}

func checkOf(r Receipt, id string) string {
	for _, c := range r.Checks {
		if c.ID == id {
			return c.Outcome
		}
	}
	return ""
}

func jsonOf(t testing.TB, v any) string {
	t.Helper()
	b, err := wire.Canonical(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}
