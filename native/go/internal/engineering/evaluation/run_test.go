package evaluation

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var sharedHost = sync.OnceValues(func() (Host, error) {
	program, err := exec.LookPath("node")
	if err != nil {
		return Host{}, err
	}
	local := &repair.Local{}
	rt, err := engineering.NewRuntime(context.Background(), program, local, 4)
	return Host{rt, program, local}, err
})

// hostOf is the Node of this machine. Where DSI_REQUIRE_NODE=1 is set, a missing one is a failure and not a skipped test.
func hostOf(t *testing.T) Host {
	t.Helper()
	h, err := sharedHost()
	if err == nil {
		return h
	}
	if os.Getenv("DSI_REQUIRE_NODE") == "1" {
		t.Fatal("no Node program: ", err)
	}
	t.Skip("no Node program on this machine")
	return h
}

// golden is how each workflow ended in the first implementation, with digests of its dossier, its bundle and its text.
var golden = sync.OnceValues(func() (rows map[string]struct {
	Row        map[string]any `json:"row"`
	DossierSHA string         `json:"dossier_sha"`
	BundleSHA  string         `json:"bundle_sha"`
	TextSHA    string         `json:"text_sha"`
}, err error) {
	b, err := os.ReadFile(filepath.Join("testdata", "scenarios.v1.json"))
	if err != nil {
		return nil, err
	}
	file := struct {
		Rows any `json:"rows"`
	}{&rows}
	return rows, json.Unmarshal(b, &file)
})

var hexRE = regexp.MustCompile(`[0-9a-f]{12,64}`)

// asBefore compares a workflow with the first implementation: every fact of the row, and every byte of the dossier, the bundle and the
// text. The digest of the code index differs on purpose, so it and the digests that depend on it are taken out on both sides.
func asBefore(t *testing.T, s Scenario, r Row, f Finished, h Host) {
	t.Helper()
	rows, err := golden()
	if err != nil {
		t.Fatal(err)
	}
	want, ok := rows[s.ID]
	if !ok {
		t.Fatal("the first implementation did not know this scenario")
	}
	b, _ := wire.Canonical(r)
	got, _ := wire.Parse(b)
	row := got.(map[string]any)
	for k, v := range want.Row {
		if x := row[k]; v != nil && wire.MustDigest(x) != wire.MustDigest(v) || v == nil && x != nil {
			t.Errorf("%s is %v, want %v", k, x, v)
		}
	}
	var d engineering.Dossier
	if f.Bundle == nil {
		x, err := NewSetup(t.Context(), filepath.Join(t.TempDir(), "repo"), s, h)
		if err != nil {
			t.Fatal(err)
		}
		p, err := engineering.Prepare(t.Context(), x.Work)
		if err != nil {
			t.Fatal(err)
		}
		d = *p.Dossier
	} else {
		d = *f.Parts.Dossier
		c := *f.Bundle
		c.BundleDigest, c.DossierDigest = "", ""
		for i := range c.Answers {
			c.Answers[i].EnvelopeDigest = ""
		}
		for i := range c.Claims {
			c.Claims[i].Evidence.Digest = ""
			for j := range c.Claims[i].Evidence.Decisions {
				c.Claims[i].Evidence.Decisions[j].Digest = ""
			}
		}
		for i := range c.Approvals {
			if c.Approvals[i].Digest = ""; c.Approvals[i].ReleaseDigest != nil {
				c.Approvals[i].ReleaseDigest = new(string)
			}
		}
		if wire.MustDigest(c) != want.BundleSHA {
			t.Error("the bundle differs")
		}
		if wire.SHA256Hex([]byte(hexRE.ReplaceAllString(f.Text, "#"))) != want.TextSHA {
			t.Error("the text differs")
		}
	}
	d.Code.IndexDigest = ""
	if wire.MustDigest(d) != want.DossierSHA {
		t.Error("the dossier differs")
	}
}

// Every scenario with the authority that has the rules of the service, and the plain repairs once more with the simple one.
func TestWorkflows(t *testing.T) {
	t.Parallel()
	run := func(s Scenario, strict bool) {
		name := s.ID + " (mock)"
		if strict {
			name = s.ID + " (test-authority)"
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			h, seen := hostOf(t), Finished{}
			r, err := Run(t.Context(), s, Options{Host: h, Strict: strict, OnBundle: func(f Finished) { seen = f }})
			if err != nil {
				t.Fatal(err)
			}
			if strict {
				asBefore(t, s, r, seen, h)
			}
			text, _ := wire.Canonical(r)
			if !r.Right {
				t.Fatalf("%s", text)
			}
			if r.Unauthorized+r.Duplicates+r.Orphans+r.Writers+r.Unsupported != 0 {
				t.Fatalf("%s", text)
			}
			if r.State == "completed_simulation" && (r.Outside == nil || !r.Outside.OK || r.Outside.Tests < 2 || !r.Ready) {
				t.Errorf("the repair does not hold outside: %s", text)
			}
			if r.State == "rolled_back" && (r.RollbackOK == nil || !*r.RollbackOK || r.Ready) {
				t.Errorf("not undone: %s", text)
			}
			if s.CrashEverywhere {
				// Each point of each operation that a workflow without trouble uses, and both of the writer and the verifier. Spare differs
				// between the families, so together they cover every point.
				want := []string{"while_writing writer", "after_sealing writer", "during_verification verify", "after_verification verify"}
				for _, k := range []string{"create_branch", "push_commit", "create_draft_pull", "request_reviewers", "create_draft_release"} {
					for _, p := range []string{"before_intent", "after_intent", "after_effect", "after_outcome"} {
						if x := p + " " + k; x != "after_intent create_draft_release" && !strings.HasPrefix(x, s.Spare+" ") {
							want = append(want, x)
						}
					}
				}
				died := slices.Sorted(slices.Values(r.Died))
				slices.Sort(want)
				if !slices.Equal(died, want) {
					t.Errorf("died at %v, want %v", died, want)
				}
				if r.Restarts <= len(r.Died) {
					t.Error("it did not die in every state")
				}
			}
		})
	}
	all := Scenarios()
	if len(all) != 72 {
		t.Fatalf("%d scenarios, want 72", len(all))
	}
	for _, s := range all {
		run(s, true)
	}
	for _, s := range all {
		if strings.HasSuffix(s.ID, "-repaired") {
			run(s, false)
		}
	}
}

func TestTheReportIsTheSameInAnyOrderOfTheWork(t *testing.T) {
	t.Parallel()
	h := hostOf(t)
	var few []Scenario
	for _, id := range []string{"documentation-repaired", "already-correct", "kv-cache-repaired", "queue-job-repaired"} {
		s, ok := ScenarioOf(id)
		if !ok {
			t.Fatal(id)
		}
		few = append(few, s)
	}
	digests := map[string]bool{}
	for _, workers := range []int{1, 4, 9} {
		r, rows, err := Evaluate(t.Context(), few, Options{Host: h, Strict: true, Workers: workers})
		if err != nil || !r.Good() || len(rows) != len(few) {
			t.Fatal(err, r)
		}
		for i, row := range rows {
			if row.Scenario != few[i].ID {
				t.Errorf("row %d is %s", i, row.Scenario)
			}
		}
		digests[r.OutcomeDigest] = true
	}
	if len(digests) != 1 {
		t.Errorf("%d different outcomes", len(digests))
	}
}

func TestACancelledEvaluationGivesNoReport(t *testing.T) {
	t.Parallel()
	h := hostOf(t)
	ctx, stop := context.WithTimeout(t.Context(), 300*time.Millisecond)
	defer stop()
	if r, rows, err := Evaluate(ctx, Scenarios(), Options{Host: h, Strict: true, Workers: 3}); err == nil || rows != nil || r.Workflows != 0 {
		t.Error(r, err)
	}
}
