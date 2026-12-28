package planning

import (
	json "encoding/json/v2"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The vectors hold inputs with the answers of the first implementation at a known revision. An answer is a digest of the
// canonical bytes, or the value itself in vectors that are made to look for a mistake.
// DSI_PLANNING_VECTORS can name a directory with more files of the same form.

type answer struct {
	Digest string `json:"digest"`
	Value  any    `json:"value"`
}

func (a answer) check(t *testing.T, what string, got any) {
	t.Helper()
	b, err := wire.Canonical(got)
	if err != nil {
		t.Errorf("%s: %v", what, err)
		return
	}
	if a.Digest != "" {
		if d := wire.SHA256Hex(b); d != a.Digest {
			t.Errorf("%s: digest %s, want %s", what, d, a.Digest)
		}
		return
	}
	if want, _ := wire.Canonical(a.Value); string(want) != string(b) {
		v, _ := wire.Parse(b)
		t.Errorf("%s: %s", what, firstDifference("", v, a.Value))
	}
}

func firstDifference(at string, got, want any) string {
	switch w := want.(type) {
	case map[string]any:
		g, ok := got.(map[string]any)
		if !ok {
			break
		}
		keys := sortedKeys(w)
		for k := range g {
			if _, ok := w[k]; !ok {
				return fmt.Sprintf("%s has the extra member %s", at, k)
			}
		}
		// Digests and Markdown sort before the values that they cover, so the last member says most.
		for _, k := range slices.Backward(keys) {
			v, ok := g[k]
			if !ok {
				return fmt.Sprintf("%s lacks the member %s", at, k)
			}
			if d := firstDifference(at+"."+k, v, w[k]); d != "" {
				return d
			}
		}
		return ""
	case []any:
		g, ok := got.([]any)
		if !ok {
			break
		}
		for i := range min(len(g), len(w)) {
			if d := firstDifference(fmt.Sprintf("%s[%d]", at, i), g[i], w[i]); d != "" {
				return d
			}
		}
		if len(g) == len(w) {
			return ""
		}
	case string:
		if g, ok := got.(string); ok {
			i := 0
			for i < len(g) && i < len(w) && g[i] == w[i] {
				i++
			}
			if i == len(g) && i == len(w) {
				return ""
			}
			from := max(0, i-60)
			got, want = g[from:min(len(g), i+300)], w[from:min(len(w), i+300)]
		}
	default:
		if got == want {
			return ""
		}
	}
	g, _ := wire.Canonical(got)
	w, _ := wire.Canonical(want)
	return fmt.Sprintf("%s\n got %.1200s\nwant %.1200s", at, g, w)
}

// everyCase calls f for each case of one kind.
func everyCase[C any](t *testing.T, kind string, f func(t *testing.T, c C)) {
	t.Helper()
	files, _ := filepath.Glob(filepath.Join("testdata", kind+".*.json"))
	if len(files) == 0 {
		t.Fatalf("no vectors for %s", kind)
	}
	if dir := os.Getenv("DSI_PLANNING_VECTORS"); dir != "" {
		more, _ := filepath.Glob(filepath.Join(dir, kind+"*.json"))
		files = append(files, more...)
	}
	for _, name := range files {
		b, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		var doc struct {
			Source string `json:"source"`
			Cases  []C    `json:"cases"`
		}
		if err := json.Unmarshal(b, &doc); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if doc.Source == "" || len(doc.Cases) == 0 {
			t.Fatalf("%s holds nothing", name)
		}
		for i, c := range doc.Cases {
			t.Run(fmt.Sprintf("%s-%d", filepath.Base(name), i), func(t *testing.T) { t.Parallel(); f(t, c) })
		}
	}
}

func refusal(err error) any {
	if e, ok := errors.AsType[*wire.Error](err); ok {
		return map[string]any{"refused": string(e.Kind) + ":" + e.Code}
	}
	return err.Error()
}

type textCase struct {
	Repo   string `json:"repo"`
	Title  string `json:"title"`
	Body   string `json:"body"`
	Expect answer `json:"expect"`
}

func TestTextRulesMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "text", func(t *testing.T, c textCase) {
		w := words(c.Body)
		if w == nil {
			w = []string{}
		}
		c.Expect.check(t, "text", map[string]any{"parse": ParseIssue(c.Repo, c.Title, c.Body), "links": StatedLinks(c.Repo, c.Title, c.Body), "safe": Safe(c.Body), "code": Code(c.Body), "words": w, "path": IsPath(c.Title)})
	})
}

type planItem struct {
	ID      string   `json:"id"`
	Title   string   `json:"title"`
	Deps    []string `json:"deps"`
	Write   Scopes   `json:"write"`
	Hours   *Hours   `json:"hours"`
	Risk    string   `json:"risk"`
	Work    string   `json:"work"`
	Unclear bool     `json:"dependencies_unknown"`
}

type planCase struct {
	Items   []planItem `json:"items"`
	Options struct {
		MaxWriters int               `json:"max_writers"`
		Done       []string          `json:"done"`
		External   map[string]string `json:"external"`
		Context    map[string]string `json:"context"`
	} `json:"options"`
	Completed map[string]string `json:"completed"`
	Expect    answer            `json:"expect"`
}

func workItems(l []planItem) []WorkItem {
	var out []WorkItem
	for _, x := range l {
		out = append(out, WorkItem{x.ID, x.Title, x.Deps, x.Write, x.Hours, x.Risk, x.Work, x.Unclear})
	}
	return out
}

func TestPlansMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "plan", func(t *testing.T, c planCase) {
		p, err := Schedule(workItems(c.Items), ScheduleOptions{c.Options.MaxWriters, c.Options.Done, c.Options.External, c.Options.Context})
		if err != nil {
			c.Expect.check(t, "plan", map[string]any{"plan": refusal(err)})
			return
		}
		got := map[string]any{"plan": p, "md": p.Markdown()}
		if saved, err := p.Checkpoint(c.Completed, 2, "2026-01-01T00:00:00Z"); err == nil {
			got["checkpoint"] = saved
			if r := p.ResumeProblems(saved); len(r) > 0 {
				t.Errorf("a fresh checkpoint cannot be continued: %v", r)
			}
		} else if len(c.Completed) > 1 {
			// Which of several mistakes is named first depended on the order of the input.
			got["checkpoint"] = map[string]any{"refused": "some"}
		} else {
			got["checkpoint"] = refusal(err)
		}
		c.Expect.check(t, "plan", got)
	})
}

// importStream writes a repository from a fast-import stream, so that both implementations read the same objects.
func importStream(t testing.TB, stream string) (dir, head string) {
	t.Helper()
	dir = t.TempDir()
	runGit(t, dir, "", "init", "-q", "--bare", "--object-format=sha1", ".")
	runGit(t, dir, stream, "fast-import", "--quiet")
	return dir, runGit(t, dir, "", "rev-parse", "refs/heads/main")
}

func runGit(t testing.TB, dir, input string, args ...string) string {
	t.Helper()
	cmd := exec.CommandContext(t.Context(), "git", append([]string{"-C", dir}, args...)...)
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "HOME=" + dir, "GIT_CONFIG_GLOBAL=" + os.DevNull, "GIT_CONFIG_NOSYSTEM=1"}
	cmd.Stdin = strings.NewReader(input)
	out, err := cmd.Output()
	if err != nil {
		t.Fatalf("git %s: %v", args[0], err)
	}
	return strings.TrimSpace(string(out))
}

type worldCase struct {
	Stream       string            `json:"stream"`
	Reference    *string           `json:"reference"`
	HistoryLimit int               `json:"history_limit"`
	Index        *Index            `json:"index"`
	Input        string            `json:"input"`
	At           string            `json:"at"`
	Ownership    any               `json:"ownership"`
	UseFacts     bool              `json:"use_facts"`
	Requests     []Request         `json:"requests"`
	Related      []int             `json:"related"`
	Expect       map[string]answer `json:"expect"`
}

func must[T any](t testing.TB) func(T, error) T {
	return func(v T, err error) T {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
		return v
	}
}

// TestWholeResultsMatchTheFirstImplementation compares facts, records, reports, plans, specifications, proposals and Markdown
// over generated repositories and backlogs.
func TestWholeResultsMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "world", func(t *testing.T, c worldCase) {
		ctx := t.Context()
		dir, head := importStream(t, c.Stream)
		facts := must[*Facts](t)(ReadRepository(ctx, ReadOptions{dir, "example/ledger", head, c.Index, c.HistoryLimit}))
		c.Expect["facts"].check(t, "facts", facts.Data)
		c.Expect["facts_digest"].check(t, "facts digest", facts.Digest)
		o := ReconcileOptions{At: c.At, ofItself: true}
		digests := []string{}
		if c.Reference != nil {
			dir, head := importStream(t, *c.Reference)
			f := must[*Facts](t)(ReadRepository(ctx, ReadOptions{Clone: dir, Repo: "other/ref", Rev: head}))
			o.References, digests = []*Facts{f}, []string{f.Digest}
		}
		c.Expect["references"].check(t, "references", digests)
		if c.Ownership != nil {
			b, _ := wire.Canonical(c.Ownership)
			o.Ownership = must[*Ownership](t)(ReadOwnership(b))
		}
		s := must[*Snapshot](t)(Normalize(must[Input](t)(ReadInput([]byte(c.Input)))))
		c.Expect["snapshot"].check(t, "snapshot", s)
		c.Expect["hotspots"].check(t, "hotspots", hotspots(facts, 1, 9))
		if !c.UseFacts {
			facts = nil
		}
		r := must[*Reconciled](t)(Reconcile(ctx, s, facts, o))
		c.Expect["report"].check(t, "report", r)
		p := must[*Proposed](t)(ProposeChanges(s, &r.Report))
		c.Expect["changes"].check(t, "changes", p)
		items, external := BacklogItems(s)
		plan := must[*Planned](t)(Schedule(items, ScheduleOptions{External: external}))
		c.Expect["plan"].check(t, "plan", plan)
		c.Expect["md"].check(t, "Markdown", []string{r.Markdown(), p.Markdown(), plan.Markdown()})
		c.Expect["catalog"].check(t, "catalog", BuildCatalog(s, facts))
		related := []*Related{}
		for _, n := range c.Related {
			related = append(related, must[*Related](t)(RelatedIssues(s, n, facts, 7)))
		}
		c.Expect["related"].check(t, "related", related)
		specs := []any{}
		for _, q := range c.Requests {
			b, err := BuildSpec(ctx, q, SpecContext{s, facts, &r.Report})
			if err != nil {
				specs = append(specs, refusal(err))
				continue
			}
			if b.Spec.Sections["evidence_and_limits"][0].Text == noFiles {
				// The first implementation left the section empty, and its command then refused its own result.
				specs = append(specs, map[string]any{"refused": "empty_section"})
				continue
			}
			specs = append(specs, map[string]any{"s": b, "md": b.Markdown(), "problems": must[[]string](t)(SpecProblems(ctx, &b.Spec, s, facts, o.References))})
		}
		c.Expect["specs"].check(t, "specs", specs)
	})
}

func TestVectorsArePresent(t *testing.T) {
	files, _ := filepath.Glob("testdata/*.json")
	if len(files) < 8 {
		t.Fatalf("only %d files", len(files))
	}
}

type inputCase struct {
	Input   string `json:"input"`
	Typed   bool   `json:"typed"`
	Refused string `json:"refused"`
	Expect  answer `json:"expect"`
}

// TestInputsAndRefusalsMatchTheFirstImplementation reads backlogs with random damage. Where the damage keeps the type of each
// field, the answer is the same. A field of a wrong type can be refused more often than before, but never less often.
func TestInputsAndRefusalsMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "input", func(t *testing.T, c inputCase) {
		var got any
		in, err := ReadInput([]byte(c.Input))
		var s *Snapshot
		if err == nil {
			s, err = Normalize(in)
		}
		if got = s; err != nil {
			got = refusal(err)
		}
		if c.Typed && c.Refused != "crash" {
			c.Expect.check(t, "input", got)
		} else if c.Refused != "" && c.Refused != "crash" && err == nil {
			t.Errorf("accepted what was refused with %s", c.Refused)
		}
	})
}
