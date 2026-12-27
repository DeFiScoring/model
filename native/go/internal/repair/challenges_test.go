package repair

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
)

// The held-out challenges of the first implementation, converted once from their frozen source files. The code was not tuned on them.
// They were written for the whole application (#49). Here they show what this package alone decides about each case.

type challenge struct {
	Source, ID, Topic, Family string
	Files                     map[string]string
	Request                   struct {
		Write []string
		Test  *struct{ Path, Content string }
	}
	Oracle     string
	Candidates []struct {
		Name    string
		Correct bool
		Files   map[string]*string
	}
}

type suite struct {
	Frozen     map[string]string
	Challenges []challenge
}

type decided struct {
	ID         string
	Limits     orchestration.Budget
	Class      *string
	Failing    []string
	Candidates []struct {
		Name, Refused, Verify                   string
		Problems, Security, Checks, Limitations []string
		Oracle                                  *bool
		End                                     string // of the whole first application, after its last repairs
	}
}

func suites(t *testing.T) (out [2]suite, want [2][]decided) {
	t.Helper()
	for i, name := range []string{"first", "second"} {
		load(t, "heldout/"+name, &out[i])
		var w struct{ Cases []decided }
		load(t, "heldout/"+name+"-decided", &w)
		want[i] = w.Cases
	}
	return out, want
}

func TestTheChallengesAreTheFrozenOnes(t *testing.T) {
	t.Parallel()
	all, _ := suites(t)
	for i, want := range [2]struct {
		challenges, cases int
		bytes             string // digest of the converted file
	}{{34, 116, "87a400ac7f198f0d4fbb74e5332504efde64d103cc8926b7016e8a9e1fcc9702"}, {16, 58, "880da0ed83754d98977aa839ed93a3c22762828446a1fdbf889d0a75dee5af7c"}} {
		s, cases, topics, families, ids := all[i], 0, map[string]bool{}, map[string]bool{}, map[string]bool{}
		for _, c := range s.Challenges {
			cases += max(1, len(c.Candidates))
			topics[c.Topic], families[c.Family], ids[c.ID] = true, true, true
			if s.Frozen[c.Source] == "" {
				t.Error("not from a frozen file:", c.ID)
			}
		}
		same(t, "counts", []int{len(s.Challenges), len(ids), cases, len(s.Frozen), len(topics)}, []int{want.challenges, want.challenges, want.cases, 12, 12})
		if i == 0 {
			same(t, "families", len(families), 12)
		}
		b, err := os.ReadFile(filepath.Join("testdata", "heldout", []string{"first", "second"}[i]+".json"))
		if err != nil {
			t.Fatal(err)
		}
		sum := sha256.Sum256(b)
		same(t, "bytes", hex.EncodeToString(sum[:]), want.bytes)
	}
}

func TestTheAnswersStayOutOfTheIndexAndTheProgram(t *testing.T) {
	t.Parallel()
	const dir = "native/go/internal/repair/testdata/heldout/"
	files, err := os.ReadDir("testdata/heldout")
	if err != nil || len(files) != 4 {
		t.Fatal(files, err)
	}
	policy, err := index.DefaultPolicy().Compile()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range files {
		same(t, f.Name(), policy.Excluded(gitread.Entry{Path: dir + f.Name(), Mode: "100644", Type: "blob", Bytes: 1, ValidPath: true}), "restricted-heldout")
	}
	sources, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range sources {
		if b, err := os.ReadFile(f); err != nil || !strings.HasSuffix(f, "_test.go") && strings.Contains(string(b), "testdata") {
			t.Error(f, err)
		}
	}
}

// outside runs the hidden test on the final files. Every test must pass, and none may be skipped.
func outside(t *testing.T, n *Node, files map[string]string, oracle string) bool {
	r := runIn(t, n, overlay(files, map[string]string{"test/oracle.test.mjs": oracle}), "test/oracle.test.mjs")
	return r.State == Passed && !slices.ContainsFunc(r.Tests, func(x Test) bool { return x.State != Passed })
}

// Set DSI_CHALLENGES=all to verify every candidate. Without it, each one is reviewed and one of 24 is also run, which takes a few seconds and not minutes.
func TestTheChallengesAreDecidedAsBefore(t *testing.T) {
	t.Parallel()
	n := node(t)
	all, want := suites(t)
	step, k := 24, 0
	if os.Getenv("DSI_CHALLENGES") == "all" {
		step = 1
	}
	for i, s := range all {
		for j, c := range s.Challenges {
			w := want[i][j]
			run := make([]bool, len(c.Candidates))
			any := step == 1
			for x := range run {
				run[x] = k%step == 0
				any = any || run[x]
				k++
			}
			t.Run(fmt.Sprintf("%s/%s", c.Topic, c.ID), func(t *testing.T) {
				t.Parallel()
				judged(t, n, c, w, any, run)
			})
		}
	}
}

func judged(t *testing.T, n *Node, c challenge, w decided, diagnose bool, run []bool) {
	same(t, "challenge", w.ID, c.ID)
	f := &fixture{repo: newRepo(t)}
	f.base = f.commit(c.Files, "base")
	f.Options = Options{Failing: Failing{Repo: gitread.Repo{Dir: f.dir}, Name: "example/challenge", Base: f.base, Workers: 2}, Budget: w.Limits, Clock: ticking()}
	f.Scope.Write = c.Request.Write
	tree := f.tree()
	var d Diagnosis
	class := ""
	if x := c.Request.Test; x != nil {
		f.TestFile, f.Regression, f.Scope.Write = x.Path, &x.Content, append(slices.Clone(f.Scope.Write), "test/")
		if diagnose {
			var err error
			if d, err = Diagnose(t.Context(), f.Failing, n); err != nil {
				t.Fatal(err)
			}
			class = d.Classification.Kind + " " + d.Classification.Reason
			same(t, "class", class, deref(w.Class))
			if !strings.HasPrefix(class, "flaky") { // a random failure can show another set of messages
				digests := []string{}
				for _, s := range d.Classification.Signatures {
					digests = append(digests, s.Digest)
				}
				same(t, "failing", digests, append([]string{}, w.Failing...))
			}
		}
	}
	var x *index.Index
	for i, one := range c.Candidates {
		old := w.Candidates[i]
		same(t, "candidate", one.Name, old.Name)
		changes := map[string]*string{}
		for p, text := range one.Files {
			changes[p] = text
		}
		if c.Request.Test != nil {
			changes[f.TestFile] = f.Regression
		}
		patch, err := MakePatch(f.Name, f.base, tree, changes)
		if err != nil || old.Refused != "" {
			wantCode(t, err, old.Refused)
			continue
		}
		s := Submission{f.Repo, f.limits(), patch, sealedDigest}
		problems := append([]string{}, PatchProblems(patch, f.limits(), tree)...)
		_, found, err := SecurityReview(t.Context(), s, security, f.Clock)
		if err != nil {
			t.Fatal(err)
		}
		same(t, one.Name, [][]string{problems, append([]string{}, found...)}, [][]string{old.Problems, old.Security})
		stopped := len(found) > 0
		if !run[i] {
			continue
		}
		if c.Oracle != "" {
			got := outside(t, n, Patched(tree, patch), c.Oracle)
			same(t, one.Name+" oracle", got, *old.Oracle)
			if one.Correct && !got { // a patch can also be wrong for the files that it changes, which the hidden test does not see
				t.Error(one.Name, "is right, but the hidden test fails")
			}
		}
		if d.Classification.Kind == "code" {
			if x == nil {
				x = f.index()
			}
			v, err := VerifyPatch(t.Context(), s, Verifier{Tools: n, Index: x, Target: d.Classification.Signatures[0], Author: writer, Verifier: verifier, Clock: f.Clock, Workers: 2})
			if err != nil {
				t.Fatal(err)
			}
			var checks []string
			for _, q := range v.Receipt.Checks {
				checks = append(checks, q.ID+" "+q.Outcome)
			}
			same(t, one.Name+" verify", []any{v.Decision.Outcome + " " + v.Decision.Reason, checks, v.Receipt.Limitations}, []any{old.Verify, old.Checks, old.Limitations})
			stopped = stopped || v.Decision.Outcome != "allow"
		}
		// What this package refuses never went on to a person or to an end in the recorded results of the whole application.
		if stopped && (old.End == "asked" || old.End == "complete") {
			t.Errorf("%s: refused here, but the application recorded %q", one.Name, old.End)
		}
	}
}
