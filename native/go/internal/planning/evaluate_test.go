package planning

import (
	json "encoding/json/v2"
	"os"
	"regexp"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestAReplayOf1640RecordsGivesSourcedRepeatableResults(t *testing.T) {
	t.Parallel()
	g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: 1, Issues: 1000, Pulls: 640}))
	dir := t.TempDir()
	b := must[synthetic.Built](t)(g.BuildRepository(t.Context(), dir))
	facts := must[*Facts](t)(ReadRepository(t.Context(), ReadOptions{Clone: dir, Repo: synthetic.Repo, Rev: b.Head, HistoryLimit: 5000}))
	e := must[*Evaluation](t)(Evaluate(t.Context(), &g.Truth, must[Input](t)(ReadInput(must[[]byte](t)(g.Input(b.SHAs)))), facts))
	same(t, "records", e.Records.Issues+e.Records.Pulls, 1640)
	same(t, "reproducible", e.Reproducible, obj{"backlog": true, "report": true, "plan": true})
	same(t, "citations", []int{e.Citations.Unresolved, e.Citations.FindingsWithoutSource, e.Citations.AlteredAccepted}, []int{0, 0, 0})
	same(t, "closure", []int{e.Closure.RecommendedByEngine, e.Closure.WrongIfClosed}, []int{0, 0})
	d := e.Dependencies
	same(t, "dependencies", []any{d.Edges.Precision, d.Edges.Recall, d.Broken.Recall, d.CyclesFound}, []any{1, 1, 1, d.CyclesPlanted})
	// Low limits on purpose: reworded duplicates are mostly missed, and the README says so.
	if r := e.Duplicates.Reported; *r.Precision < 0.9 || *r.RecallByLevel["copy"] != 1 {
		t.Errorf("duplicates: %+v", r)
	}
	// The whole evaluation of the first implementation at revision 09abcca, so precision and recall are exactly the old ones.
	same(t, "digest", must[string](t)(wire.Digest(e)), "592dc2ebf5b93e4565a063ac2199fe765b3aec0498e5192ca807bcbc12567cf1")
}

func TestTheDuplicateLimitIsTheOneThatDevelopmentDataChooses(t *testing.T) {
	t.Parallel()
	same(t, "limit", must[LimitScore](t)(chooseLimit(101, 1000, structural)).Min, DefaultLimits.Duplicate)
}

func TestAScoreWithoutADenominatorIsNull(t *testing.T) {
	if scoreOf(nil, []int{1}).Precision != nil || scoreOf([]int{1}, nil).Recall != nil {
		t.Error("an empty case must not look perfect")
	}
}

func TestTheGeneratorIsRepeatableAndSeedsDiffer(t *testing.T) {
	of := func(seed int) string {
		g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: seed, Issues: 50, Pulls: 20}))
		return wire.MustDigest([]any{g.Truth, g.Files, g.Commits, string(must[[]byte](t)(g.Input(nil)))})
	}
	first := of(1)
	if again := of(1); first != again || first == of(2) {
		t.Error("the same seed must give the same backlog, and another seed another one")
	}
}

func TestPlanningHasNoNetworkClientAndNoWayToWriteToGitHub(t *testing.T) {
	live, files := regexp.MustCompile(`"net/|"net"|http\.|githubsnapshot\.(?:HTTP|NewClient|Collect|Retry)|"(?:POST|PATCH|PUT|DELETE)"`), 0
	for _, dir := range []string{".", "synthetic"} {
		for _, e := range must[[]os.DirEntry](t)(os.ReadDir(dir)) {
			if !strings.HasSuffix(e.Name(), ".go") || strings.HasSuffix(e.Name(), "_test.go") {
				continue
			}
			files++
			if m := live.Find(must[[]byte](t)(os.ReadFile(dir + "/" + e.Name()))); m != nil {
				t.Errorf("%s has %s", e.Name(), m)
			}
		}
	}
	if files <= 10 {
		t.Errorf("only %d files", files)
	}
}

// The faster planner must give the results of the first one. The digests come from revision 194aad0, before the change.
func TestResultsEqualThoseOfTheFirstPlanner(t *testing.T) {
	var golden struct {
		Seeds map[int]map[string]string `json:"seeds"`
	}
	if err := json.Unmarshal(must[[]byte](t)(os.ReadFile("testdata/before-index.v1.json")), &golden); err != nil {
		t.Fatal(err)
	}
	same(t, "seeds", len(golden.Seeds), 4)
	for seed, want := range golden.Seeds {
		t.Run("seed "+itoa(seed), func(t *testing.T) { t.Parallel(); same(t, "digests", firstPlanner(t, seed), want) })
	}
}

// firstPlanner uses hub directories, nested scopes, items without a scope and short histories.
func firstPlanner(t *testing.T, seed int) map[string]string {
	split, limit := "development", 5000
	if seed%2 == 1 {
		split = "test"
	}
	if seed%3 == 0 {
		limit = 40
	}
	g, dir := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: seed, Issues: 150 + seed*30, Pulls: 120, Split: split})), t.TempDir()
	b := must[synthetic.Built](t)(g.BuildRepository(t.Context(), dir))
	facts := must[*Facts](t)(ReadRepository(t.Context(), ReadOptions{Clone: dir, Repo: testRepo, Rev: b.Head, HistoryLimit: limit}))
	in, r := must[Input](t)(ReadInput(must[[]byte](t)(g.Input(b.SHAs)))), synthetic.NewRandom(seed*77)
	pick := func(l ...string) string { return l[r.Int(len(l))] }
	for _, x := range in.Issues.Items {
		if r.Chance(0.2) {
			x["body"] = x["body"].(string) + "\n\nOwned paths · `src/" + pick("invoice", "ledger", "webhook") + pick("/", "", "/parser.mjs") + "`"
		}
	}
	s := must[*Snapshot](t)(Normalize(in))
	// Two parts were added after the digests: the time of reading, and findings about names that do not exist.
	built := reconciled(t, s, facts)
	same(t, "time of reading", built.Report.Inputs.ReadAt, s.ObservedAt)
	// The native report now cites the scope that actually overlaps the pull. Verify that
	// corrected evidence before projecting only the historical citation for the old digest.
	for i := range built.Report.Findings {
		f := &built.Report.Findings[i]
		if f.Reason != "unlinked_pull_request_changes_owned_paths" {
			continue
		}
		x := s.issue(f.Subjects[0].Number)
		p := s.pull(f.Subjects[1].Number)
		if x == nil || p == nil || len(x.Parsed.OwnedPaths) == 0 || len(f.Evidence) != 2 {
			t.Fatal("unlinked pull lacks its source")
		}
		owned := x.Parsed.OwnedPaths
		var overlapping *PathMention
		for _, path := range p.Paths {
			for j := range owned {
				if Covers(owned[j].Path, path.Path) {
					overlapping = &owned[j]
					break
				}
			}
			if overlapping != nil {
				break
			}
		}
		if overlapping == nil {
			t.Fatal("reported pull does not overlap its issue")
		}
		want := s.LocateIssue(x, Span{overlapping.Start, overlapping.End})
		if want == nil {
			t.Fatal("overlapping scope has no source")
		}
		same(t, "corrected overlapping citation", f.Evidence[1], *want)
		old := owned[0]
		f.Evidence[1] = *s.LocateIssue(x, Span{old.Start, old.End})
	}
	report := must[any](t)(wire.Parse(must[[]byte](t)(wire.Canonical(built.Report)))).(obj)
	delete(report["inputs"].(obj), "read_at")
	delete(report["counts"].(obj), "missing_named_part")
	report["findings"] = slices.DeleteFunc(report["findings"].([]any), func(f any) bool { return f.(obj)["kind"] == "missing_named_part" })
	out := map[string]string{"report": wire.MustDigest(report)}
	for _, how := range []method{lexical, structural} {
		for name, least := range map[string]float64{"0": 0, "0.3": 0.3, "0.6": 0.6} {
			out[string(how)+" "+name] = wire.MustDigest(similarPairs(issuePointers(s.Issues), how, least))
		}
	}
	var list []WorkItem
	for id := range 200 {
		x := WorkItem{ID: itoa(id), Title: "t" + itoa(id), Risk: "low"}
		if id > 0 {
			two := []int{r.Int(id), r.Int(id)}
			for _, d := range two[:r.Int(3)] {
				if !slices.Contains(x.Deps, itoa(d)) {
					x.Deps = append(x.Deps, itoa(d))
				}
			}
		}
		if !r.Chance(0.1) {
			if x.Write = (Scopes{}); !r.Chance(0.1) {
				p := pick("a", "a/", "a/b", "a/b/c", "b", "b/x/", "c//", "c/")
				if !r.Chance(0.5) {
					p += itoa(r.Int(40))
				}
				x.Write = Scopes{p}
			}
		}
		if !r.Chance(0.2) {
			h := Hours{float64(r.Int(2)), float64(2 + r.Int(3)*r.Int(2)), 9}
			slices.Sort(h[:])
			x.Hours = &h
		}
		x.DependenciesUnknown = r.Chance(0.03)
		list = append(list, x)
	}
	items, external := BacklogItems(s)
	for _, n := range []int{1, 4, 99} {
		out["plan "+itoa(n)] = wire.MustDigest([]string{scheduled(t, items, ScheduleOptions{External: external, MaxWriters: n}).Digest, scheduled(t, list, ScheduleOptions{MaxWriters: n}).Digest})
	}
	return out
}

func TestThePathIndexNeverMissesAPairThatAFullComparisonFinds(t *testing.T) {
	r := synthetic.NewRandom(5)
	pick := func(l ...string) string { return l[r.Int(len(l))] }
	var lists [][]string
	for range 150 {
		var l []string
		for range r.Int(4) {
			var parts []string
			for range 1 + r.Int(4) {
				parts = append(parts, pick("a", "b", "ab"))
			}
			l = append(l, strings.Join(parts, "/")+pick("", "/", ".js"))
		}
		lists = append(lists, l)
	}
	hit := func(x, y []string) bool {
		return slices.ContainsFunc(x, func(p string) bool {
			return slices.ContainsFunc(y, func(q string) bool { return Covers(p, q) || Covers(q, p) })
		})
	}
	want := [][2]int{}
	for i := range lists {
		for j := i + 1; j < len(lists); j++ {
			if hit(lists[i], lists[j]) {
				want = append(want, [2]int{i, j})
			}
		}
	}
	got := overlappingPairs(lists)
	if len(want) <= 100 || len(got) >= 150*149/2 {
		t.Errorf("%d wanted, %d found", len(want), len(got))
	}
	same(t, "pairs", filter(got, func(p [2]int) bool { return hit(lists[p[0]], lists[p[1]]) }), want)
	same(t, "inside", newScopeIndex([]scopeEntry{{0, "src/a/x.js"}, {1, "src/ab"}}).inside("src/a/"), []int{0})
}

func TestAHubThatEveryoneNamesDoesNotHideAPair(t *testing.T) {
	same(t, "pairs", overlappingPairs([][]string{{"src/"}, {"src/a"}, {"src/b"}, {"docs/"}}), [][2]int{{0, 1}, {0, 2}})
}

func TestTheEmbeddedWorkflowsEqualTheFirstFile(t *testing.T) {
	first, err := os.ReadFile("../../../../src/planning/workflows.v1.json")
	if err != nil {
		t.Log("the first file is gone, so only the digest of its bytes is compared")
	} else if string(first) != string(workflowsJSON) {
		t.Error("the embedded copy differs from src/planning/workflows.v1.json")
	}
	same(t, "digest", wire.SHA256Hex(workflowsJSON), "29d7e69fb7907a71e9c3e2b51b8e63493959f11cc272e3788230927198a8cce1")
}

// The digests are of the keys of the first implementation, whose lower case follows the special cases of Unicode.
func TestTheExactKeyLowersEveryScript(t *testing.T) {
	for text, want := range map[string]string{
		"İSTANBUL kapandı ΟΔΟΣ ΣΑΣ ΑΣ. Σ ΑΣ'Β ẞtraße K Å ǅ ΌΣ1 aΣ\u0301 b": "ccff220d95272c3f788c83f1c5f573102a98c616722b23c8214716d772db16b5",
		"İ": "0024ce7628d1f8b8c12234b794a9da189895837c3b9166ae180e3af5f74bdae4", "ΑΣ-ΑΣ_ΑΣ": "cda770ce284a7cea0a1f0c21e3b7d4c7e98cb29207a71900346b9d5ceacbd85b",
	} {
		same(t, text, wire.SHA256Hex([]byte(exactKey(&Issue{Title: text, Body: text + "\n" + text}))), want)
	}
}
