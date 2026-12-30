package planning

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	codeindex "github.com/DeFiScoring/model/native/go/internal/index"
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
			switch r.Expect.Digest {
			case "42bde1cccfbdf81cfa55559066739520794f4012461e17c77f84c17c480c593b",
				"915db0ffa00a6e6b775e9bbf256d82129b47fbc298656605d89fbf4263eb91f1",
				"fdcec09ded7ad76b7cf7417c00e584877a6118f3b874932fbb9137ed688cb7d7",
				"d9faf6b41d20912c271738d54cfc4a0d80cb240720381a8596aabb0478e9bf88",
				"22e791020bd62cdc7d1d6925db98ccc17e4830fbe23bff6c366ba5b061afada6",
				"255dcffb281946d455cc894ec14b647b0bcd69fe20103e505f14530777324ce0":
				// These six recorded successful calls used an index made by the legacy extractor.
				// Current planning must refuse it and must still run each command with a real current index.
				same(t, "legacy index is refused", runCommand(t, args...), obj{"refused": "drift:index_not_reusable"})
				options := must[*arguments](t)(parseArgs(args))
				native := must[*codeindex.Built](t)(codeindex.Build(t.Context(), gitread.Repo{Dir: repo}, codeindex.Options{
					Name: options.v["name"], Rev: options.v["rev"],
				}))
				path := must[string](t)(codeindex.Save(t.TempDir(), native))
				for i, arg := range args {
					if arg == "--index" {
						args[i+1] = path
						break
					}
				}
				got := runCommand(t, args...)
				result, ok := got.(obj)
				if !ok || result["code"] != 0 || result["text"] == "" {
					t.Fatalf("current index did not serve %s: %v", r.Args[0], got)
				}
				same(t, "current indexed command is reproducible", runCommand(t, args...), got)
			default:
				r.Expect.check(t, strings.Join(r.Args, " "), runCommand(t, args...))
			}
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
