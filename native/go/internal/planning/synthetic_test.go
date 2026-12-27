package planning

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type syntheticCase struct {
	Seed         int               `json:"seed"`
	Issues       int               `json:"issues"`
	Pulls        int               `json:"pulls"`
	Split        string            `json:"split"`
	HistoryLimit int               `json:"history_limit"`
	Expect       map[string]answer `json:"expect"`
}

// TestSyntheticBacklogsMatchTheFirstImplementation compares generated backlogs, their repositories, the similarity scores and
// the evaluation. The evaluation holds precision and recall, so those are exactly the old ones.
func TestSyntheticBacklogsMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "synthetic", func(t *testing.T, c syntheticCase) {
		ctx := t.Context()
		g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: c.Seed, Issues: c.Issues, Pulls: c.Pulls, Split: c.Split}))
		dir := t.TempDir()
		b := must[synthetic.Built](t)(g.BuildRepository(ctx, dir))
		raw := must[[]byte](t)(g.Input(b.SHAs))
		c.Expect["input"].check(t, "input", must[any](t)(wire.Parse(raw)))
		c.Expect["truth"].check(t, "truth", g.Truth)
		c.Expect["head"].check(t, "head", b.Head)
		facts := must[*Facts](t)(ReadRepository(ctx, ReadOptions{Clone: dir, Repo: synthetic.Repo, Rev: b.Head, HistoryLimit: c.HistoryLimit}))
		c.Expect["facts"].check(t, "facts", facts.Digest)
		in := must[Input](t)(ReadInput(raw))
		s := must[*Snapshot](t)(Normalize(in))
		pairs := map[string][]similarPair{}
		for _, how := range []method{exactText, lexical, structural} {
			for _, least := range []float64{0, 0.3, 0.48, 0.6} {
				pairs[fmt.Sprintf("%s %v", how, least)] = similarPairs(issuePointers(s.Issues), how, least)
			}
		}
		c.Expect["pairs"].check(t, "pairs", pairs)
		c.Expect["report"].check(t, "report", must[*Reconciled](t)(Reconcile(ctx, s, nil, ReconcileOptions{})))
		items, external := BacklogItems(s)
		c.Expect["plan"].check(t, "plan", must[*Planned](t)(Schedule(items, ScheduleOptions{External: external})).Digest)
		c.Expect["evaluation"].check(t, "evaluation", must[*Evaluation](t)(Evaluate(ctx, &g.Truth, in, facts)))
		c.Expect["limits"].check(t, "limits", must[LimitScore](t)(chooseLimit(c.Seed, 60, structural)))
	})
}

type commandCase struct {
	Stream string            `json:"stream"`
	Files  map[string]string `json:"files"`
	Runs   []struct {
		Args   []string `json:"args"`
		Expect answer   `json:"expect"`
	} `json:"runs"`
}

func runCommand(t *testing.T, args ...string) any {
	t.Helper()
	var out bytes.Buffer
	code, err := Command.Run(t.Context(), args, wire.IO{Out: &out, Err: io.Discard, In: strings.NewReader("")})
	if err != nil {
		if out.Len() > 0 {
			t.Errorf("a refused command printed %q", out.String())
		}
		return refusal(err)
	}
	return obj{"code": code, "text": out.String()}
}

// TestTheCommandMatchesTheFirstImplementation compares the printed bytes and the refusals of every action.
// Two answers are new on purpose: --at with something that is no time, and an ownership file that names issue 0, are refused. The
// first implementation accepted both and then compared with nothing.
func TestTheCommandMatchesTheFirstImplementation(t *testing.T) {
	everyCase(t, "command", func(t *testing.T, c commandCase) {
		repo, _ := importStream(t, c.Stream)
		dir := t.TempDir()
		for name, text := range c.Files {
			if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		place := strings.NewReplacer("{dir}", dir, "{repo}", repo)
		for _, r := range c.Runs {
			args := []string{}
			for _, a := range r.Args {
				args = append(args, place.Replace(a))
			}
			r.Expect.check(t, strings.Join(r.Args, " "), runCommand(t, args...))
		}
	})
}

func TestUnknownOptionsAreRefusedAndTheBenchReportsItsResults(t *testing.T) {
	t.Parallel()
	for _, args := range [][]string{{"report", "--publish"}, {"report", "--backlog"}, {"report", "--markdown=yes"}} {
		same(t, strings.Join(args, " "), runCommand(t, args...), obj{"refused": "usage:bad_arguments"})
	}
	got, ok := runCommand(t, "bench", "--records", "100", "--seed", "3").(obj)
	if !ok {
		t.Fatal("no result")
	}
	v, _ := must[any](t)(wire.Parse([]byte(got["text"].(string)))).(obj)
	same(t, "records", v["records"], obj{"issues": 61, "pulls": 39})
	same(t, "times", sortedKeys(v["milliseconds"].(obj)), []string{"normalize", "read_repository", "reconcile", "schedule"})
}
