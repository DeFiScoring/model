//go:build authority && intelligence

package orchestration

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// One machine with the real programs: the authority and the recovery in Rust, inference in Python and the task store in Go. A backup is
// older than what happened after it, so nothing that was stopped, withdrawn or used in between may come back with it.

const (
	stateRevision = "0123456789012345678901234567890123456789"
	// It writes the private stores of the Python part as its commands do. The reservation stays open, as after a crash.
	pythonStores = `
import sys
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.telemetry.ledger import open_ledger
home, step = sys.argv[1:]
Journal(dir=f"{home}/attempts", watermark=f"{home}/watermarks/attempts.json").append({"type": "synthetic", "step": step})
if step == "first":
    ledger = open_ledger(file=f"{home}/attempts/ask-1.jsonl")
    ledger.append({"event_id": "r1", "kind": "reserve", "reservation_id": "t:1", "attempt": 1, "task_id": "t", "pool": "ask", "owner": "o",
        "tokens_reserved": 5, "wall_reserved_ms": 1, "steps": 1, "shared_bytes": 0, "own_bytes": 0})
    ledger.close()
`
)

// drill is the machine. home is DSI_HOME, and marks and anchors stay on the machine when a backup is restored.
type drill struct {
	*real
	home, marks, anchors             string
	recovery, intelligence, pythonIn string
}

func newDrill(t testing.TB) *drill {
	t.Helper()
	program := func(variable string) string {
		p, err := filepath.EvalSymlinks(os.Getenv(variable))
		if err != nil || !filepath.IsAbs(p) {
			t.Fatal(variable + " must be the absolute path of an installed program")
		}
		return p
	}
	r := withService(t)
	d := &drill{real: r, home: r.w.Place("home"), anchors: r.w.Place("home-anchor"), intelligence: program("DSI_INTELLIGENCE_BIN")}
	d.recovery = filepath.Join(filepath.Dir(program("DSI_AUTHORITY_BIN")), "dsi-recovery")
	d.pythonIn, d.marks = filepath.Join(filepath.Dir(d.intelligence), "python"), filepath.Join(d.home, "watermarks")
	env := variables("DSI_HOME", d.home, "HOME", r.w.Place(""))
	must(wire.StoreDir("tasks", env))(t)
	d.open(d.home)
	d.o.o.Anchor = must(AnchorFile("tasks", env))(t)
	d.open(d.home)
	return d
}

// open points the scheduler at the tasks below a folder.
func (d *drill) open(home string) {
	d.Helper()
	d.o.file = filepath.Join(home, "tasks", "tasks.sqlite")
	d.o.restart()
}

// run gives the exit code and the output of a program. A refusal is text, and everything else is JSON.
func (d *drill) run(home, program string, args ...string) (int, string) {
	d.Helper()
	c := exec.Command(program, args...)
	c.Env, c.Dir = []string{"PATH=/usr/bin:/bin", "HOME=" + d.w.Place(""), "DSI_HOME=" + home}, d.w.Place("")
	out, err := c.CombinedOutput()
	var exit *exec.ExitError
	if err != nil && !errors.As(err, &exit) {
		d.Fatal(err)
	}
	return c.ProcessState.ExitCode(), strings.TrimSpace(string(out))
}

func (d *drill) ok(home, program string, args ...string) string {
	d.Helper()
	code, out := d.run(home, program, args...)
	if code != 0 {
		d.Fatalf("%s %s: exit %d: %s", filepath.Base(program), args[0], code, out)
	}
	return out
}

func jsonOf(t testing.TB, text string) doc {
	t.Helper()
	return must(wire.Parse([]byte(text)))(t).(map[string]any)
}

func (d *drill) python(step string) {
	d.Helper()
	d.ok(d.home, d.pythonIn, "-c", pythonStores, d.home, step)
}

func (d *drill) backup(name string) string {
	d.Helper()
	// Its writers are stopped, as the runbook says.
	check(d.TB, d.o.s.Close())
	to := d.w.Place(name)
	d.ok(d.home, d.recovery, "backup", "--out", to, "--anchor", d.w.Place("anchor"), "--floor", d.marks, "--revision", stateRevision, "--store", "authority:authority="+d.w.Place("state"),
		"--store", "attempts:files="+filepath.Join(d.home, "attempts"), "--store", "tasks:files="+filepath.Join(d.home, "tasks"))
	d.o.s = must(Open(bg, d.o.file, d.o.o))(d.TB)
	return to
}

func (d *drill) restoreArgs(backup, to, anchor string) []string {
	return []string{"restore", "--backup", backup, "--to", to, "--anchor", anchor, "--unchecked", "attempts", "--unchecked", "tasks"}
}

// checks asks both languages about a copy, twice, and shows that they change nothing.
func (d *drill) checks(copied, marks, anchors string) (python, tasks doc) {
	d.Helper()
	before := files(d.TB, copied, d.home, d.anchors)
	look := func() (doc, doc) {
		_, a := d.run(copied, d.intelligence, "restored", "check", copied, "--watermarks", marks)
		report, _, err := restored(bg, copied, anchors)
		check(d.TB, err)
		return jsonOf(d.TB, a), jsonOf(d.TB, string(must(wire.Canonical(report))(d.TB)))
	}
	python, tasks = look()
	againPython, againTasks := look()
	equal(d.TB, []any{againPython, againTasks}, []any{python, tasks})
	equal(d.TB, files(d.TB, copied, d.home, d.anchors), before)
	return python, tasks
}

func store(t testing.TB, report doc, name string) doc {
	t.Helper()
	for _, s := range report["stores"].([]any) {
		if s := s.(map[string]any); s["store"] == name {
			return s
		}
	}
	return nil
}

// use points the authority and the scheduler at the copy, as a person does after the checks.
func (d *drill) use(copied string) {
	d.Helper()
	check(d.TB, os.Rename(d.w.Place("state"), d.w.Place("state-before")))
	check(d.TB, os.Rename(filepath.Join(copied, "authority"), d.w.Place("state")))
	d.open(copied)
}

func TestAnOldBackupBringsNothingBack(t *testing.T) {
	t.Parallel()
	d := newDrill(t)
	d.ok(d.home, d.intelligence, "inference", "enable")
	d.python("first")
	reviewed, now := d.seal("reviewed"), wall()
	held := realTask("held")
	must(d.o.s.Propose(bg, held, hostActor, now))(t)
	must(d.o.s.Accept(bg, held.ID, hostActor, now))(t)
	token := must(lease(d.o.s, held.ID, "wt.held", modelWriter, 3600_000, now))(t)
	unused, candidate := d.verification(reviewed), must(d.o.s.Candidate(bg, reviewed.ID))(t).Digest
	// Copying it takes long enough to be interrupted.
	check(t, os.WriteFile(filepath.Join(d.home, "attempts", "large.bin"), make([]byte, 96<<20), 0o600))
	backup := d.backup("backup")
	copiedAt := time.Now()

	// What the backup does not know.
	yes(t, d.review(reviewed.ID, "verification", unused))
	d.python("second")
	d.python("third")
	d.ok(d.home, d.intelligence, "inference", "stop")
	must(d.o.s.Cancel(bg, held.ID, hostActor, wall()))(t)
	d.w.Revoke("actor", toolGuard.ID)
	d.w.Halt()

	// The restore is killed while it copies. Nothing has the final name, and the same command starts again.
	target := d.w.Place("restored")
	first := exec.Command(d.recovery, d.restoreArgs(backup, target, d.w.Place("anchor"))...)
	first.Env = []string{}
	check(t, first.Start())
	for begun, end := false, time.Now().Add(20*time.Second); !begun; time.Sleep(time.Millisecond) {
		names := must(os.ReadDir(d.w.Place("")))(t)
		for _, n := range names {
			begun = begun || strings.Contains(n.Name(), "restored") // its unfinished folder is beside the target
		}
		if time.Now().After(end) {
			t.Fatal("the restore did not begin")
		}
	}
	check(t, first.Process.Signal(syscall.SIGKILL))
	_ = first.Wait()
	if first.ProcessState.Success() {
		t.Fatal("the restore ended before it was killed")
	}
	if _, err := os.Lstat(target); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("an interrupted restore has its final name", err)
	}
	began := time.Now()
	told := jsonOf(t, d.ok(d.home, d.recovery, d.restoreArgs(backup, target, d.w.Place("anchor"))...))
	took := time.Since(began)
	equal(t, []any{told["halted"], told["inference_stopped"]}, []any{true, []any{"attempts/inference.switch"}})
	if told["lost_audit_entries"].(float64) < 1 {
		t.Error("the restore reports no loss", told)
	}

	python, tasks := d.checks(target, d.marks, d.anchors)
	equal(t, []any{python["state"], store(t, python, "attempts")["code"]}, []any{"refused", "journal_behind_watermark"})
	ledgers := store(t, python, "attempts/ledgers")
	equal(t, []any{ledgers["state"], ledgers["entries"], ledgers["unsettled"], store(t, python, "attempts/inference.switch")}, []any{"unproven", 1.0, 1.0, doc(nil)})
	equal(t, []any{tasks["state"], tasks["code"], store(t, tasks, "tasks")["leases"]}, []any{"refused", "store_rolled_back", 2.0})

	// Somebody uses the copy in spite of that.
	d.use(target)
	equal(t, d.ok(target, d.intelligence, "inference", "status"), "stopped")
	_, err := d.o.s.Start(bg, held.ID, modelWriter, token, wall())
	refused(t, err, "store_rolled_back")
	refused(t, d.standing(must(AskReview(reviewed, "verification", candidate, unused.Receipt))(t)), "halted")

	// A person signs for the authority and for the tasks. Everything that was open goes to a person, and nothing that was used counts again.
	d.w.Resume()
	_, e := d.adoption(by{})
	for _, skew := range []int64{-3600_000, 3600_000} {
		if err := d.o.s.AdoptRestored(bg, e, wall()+skew); err == nil {
			t.Error("a decision counts at a wrong time", skew)
		}
	}
	_, e = d.adoption(by{})
	yes(t, d.o.s.AdoptRestored(bg, e, wall()))
	for _, id := range []string{held.ID, reviewed.ID} {
		equal(t, get(t, d.o.s, id).State, AwaitingHuman)
	}
	if _, err := d.o.s.Start(bg, held.ID, modelWriter, token, wall()); err == nil {
		t.Error("a lease of the backup counts")
	}
	// The review was used after the backup, and the copy does not know that. A restore starts a new epoch, so no older signature counts.
	next := d.seal("next")
	asked := must(AskReview(reviewed, "verification", candidate, unused.Receipt))(t)
	_, err = servicetest.RemoteBy(d.host).Verify(bg, realHost.Request(asked), unused.Decision)
	refused(t, err, "authority_epoch_changed")
	refused(t, d.review(next.ID, "security", d.signed(next, "security", nil, by{})), "reviewer_withdrawn")
	fresh := realTask("fresh")
	must(d.o.s.Propose(bg, fresh, hostActor, wall()))(t)
	must(d.o.s.Accept(bg, fresh.ID, hostActor, wall()))(t)
	if later := must(lease(d.o.s, fresh.ID, "wt.held", modelWriter, 60_000, wall()))(t); later <= token {
		t.Error("a new token does not lock out the old writer", later, token)
	}
	t.Logf("restored in %d ms, in use again %d ms after the backup, %v audit entries lost", took.Milliseconds(), time.Since(copiedAt).Milliseconds(), told["lost_audit_entries"])
}

func TestTheNewestBackupOpensAgainAfterAPersonLooked(t *testing.T) {
	t.Parallel()
	d := newDrill(t)
	d.ok(d.home, d.intelligence, "inference", "enable")
	d.python("first")
	d.seal("a")
	backup, target := d.backup("backup"), d.w.Place("restored")

	// A wrong or a missing anchor, and a file that was cut.
	code, _ := d.run(d.home, d.recovery, d.restoreArgs(backup, target, servicetest.New(t).Place("anchor"))...)
	equal(t, code, wire.Exit[wire.Refused])
	empty := d.w.Place("empty")
	check(t, os.Mkdir(empty, 0o700))
	code, _ = d.run(d.home, d.recovery, d.restoreArgs(backup, target, empty)...)
	equal(t, code, wire.Exit[wire.Unavailable])
	cut := filepath.Join(backup, "stores", "tasks", "tasks.sqlite")
	good := bytesOf(t, cut)
	check(t, os.WriteFile(cut, good[:len(good)/2], 0o600))
	code, _ = d.run(d.home, d.recovery, d.restoreArgs(backup, target, d.w.Place("anchor"))...)
	equal(t, code, wire.Exit[wire.Drift])
	check(t, os.WriteFile(cut, good, 0o600))
	if _, err := os.Lstat(target); err == nil {
		t.Fatal("a refused restore left a folder")
	}

	d.w.Halt()
	d.ok(d.home, d.recovery, d.restoreArgs(backup, target, d.w.Place("anchor"))...)
	python, tasks := d.checks(target, d.marks, d.anchors)
	// Only the records of what each run may spend have no watermark.
	why := map[string]any{}
	for _, s := range python["stores"].([]any) {
		s := s.(map[string]any)
		why[s["store"].(string)] = s["state"]
	}
	equal(t, []any{python["state"], why}, []any{"unproven", doc{"attempts": "current", "attempts/ledgers": "unproven"}})
	equal(t, tasks["state"], "current")
	python, tasks = d.checks(target, empty, empty)
	equal(t, []any{python["state"], tasks["state"]}, []any{"refused", "unproven"})

	d.use(target)
	equal(t, d.ok(target, d.intelligence, "inference", "status"), "stopped")
	d.w.Resume()
	equal(t, d.ok(target, d.intelligence, "inference", "enable"), "enabled")
	// A person enabled it here, and not in the store that it came from.
	yes(t, d.review("task.a", "verification", d.verification(get(t, d.o.s, "task.a"))))
}

func TestCheckedRestoreUsesBothInstalledVerifiersBeforeAdvancingAuthority(t *testing.T) {
	t.Parallel()
	d := newDrill(t)
	d.ok(d.home, d.intelligence, "inference", "enable")
	d.python("first")
	task, now := realTask("recovery"), wall()
	must(d.o.s.Propose(bg, task, hostActor, now))(t)
	must(d.o.s.Accept(bg, task.ID, hostActor, now))(t)
	must(lease(d.o.s, task.ID, "wt.recovery", modelWriter, 3600_000, now))(t)
	held := d.backup("while-held")
	target, anchor := d.w.Place("restored"), d.w.Place("anchor")
	args := func(backup string) []string {
		return []string{"restore", "--backup", backup, "--to", target, "--anchor", anchor,
			"--python-verifier", d.intelligence, "--python-watermarks", d.marks,
			"--task-verifier", filepath.Join(filepath.Dir(d.recovery), "dsi-engineering"), "--task-anchor", d.anchors}
	}
	meter := []string{"--metering-baseline", filepath.Join(d.home, "attempts")}
	refusedBeforeRecovery := func(args []string, reason string) {
		t.Helper()
		prior := files(t, d.home, anchor, d.anchors)
		code, detail := d.run(d.home, d.recovery, args...)
		if code != wire.Exit[wire.Refused] || !strings.Contains(detail, reason) {
			t.Fatalf("restore returned %d %q, want %s", code, detail, reason)
		}
		if _, err := os.Lstat(target); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("a refused restore had a target: %v", err)
		}
		equal(t, files(t, d.home, anchor, d.anchors), prior)
	}
	refusedBeforeRecovery(append(args(held), meter...), "restore_task_leases_present")

	must(d.o.s.Cancel(bg, task.ID, hostActor, wall()))(t)
	newest := d.backup("after-cancel")
	d.w.Halt()
	d.ok(d.home, d.intelligence, "inference", "stop")
	refusedBeforeRecovery(args(newest), "restore_store_unproven")
	start := time.Now()
	report := jsonOf(t, d.ok(d.home, d.recovery, append(args(newest), meter...)...))
	equal(t, report["inference_stopped"], []any{"attempts/inference.switch"})
	equal(t, report["unchecked"], []any{})
	equal(t, report["halted"], true)
	for _, name := range []string{"python", "tasks"} {
		entry := report["verification"].(map[string]any)[name].(map[string]any)
		if digest, _ := entry["report_digest"].(string); len(digest) != 64 {
			t.Fatalf("missing %s verification digest", name)
		}
	}
	floor := report["verification"].(map[string]any)["authority"].(map[string]any)
	if digest, _ := floor["audit_head"].(string); len(digest) != 64 || floor["epoch"].(float64) < 1 {
		t.Fatal("missing recovered authority floor")
	}
	equal(t, d.ok(target, d.intelligence, "inference", "status"), "stopped")
	t.Logf("checked restore took %d ms; audit entries lost: %v", time.Since(start).Milliseconds(), report["lost_audit_entries"])
}
