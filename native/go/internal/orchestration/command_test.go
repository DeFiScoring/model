package orchestration

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func variables(pairs ...string) wire.Env {
	return func(name string) string {
		for i := 0; i < len(pairs); i += 2 {
			if pairs[i] == name {
				return pairs[i+1]
			}
		}
		return ""
	}
}

// cli runs the command with its own private state.
func cli(t testing.TB, home string) (run func(args ...string) (map[string]any, error), env wire.Env) {
	t.Helper()
	env = variables("DSI_HOME", home, "HOME", t.TempDir())
	return func(args ...string) (map[string]any, error) {
		var out bytes.Buffer
		if _, err := Command.Run(bg, args, wire.IO{Out: &out, Err: &out, Env: env}); err != nil {
			if out.Len() != 0 {
				t.Error("output beside an error")
			}
			return nil, err
		}
		return must(wire.Parse(out.Bytes()))(t).(map[string]any), nil
	}, env
}

func propose(t testing.TB, home string, env wire.Env) {
	t.Helper()
	s := must(Open(bg, filepath.Join(home, "tasks", "tasks.sqlite"), Options{Anchor: must(AnchorFile("tasks", env))(t)}))(t)
	must(s.Propose(bg, task("a"), lead, at(0)))(t)
	check(t, s.Close())
}

func TestTheCommandListsAndCancelsTasks(t *testing.T) {
	t.Parallel()
	home := filepath.Join(t.TempDir(), "home")
	run, env := cli(t, home)
	equal(t, must(run("list"))(t), doc{"rolled_back": nil, "tasks": []any{}})
	propose(t, home, env)
	for _, x := range []struct {
		args string
		code string
	}{
		{"cancel task.a", "usage:actor_required"}, {"", "usage:unknown_action"}, {"rm", "usage:unknown_action"}, {"show", "usage:argument_required"}, {"profile astrology", "abstained:unsupported_specialty"},
		{"show task.none", "usage:unknown_task"}, {"cancel task.a --actor", "usage:bad_option"}, {"cancel task.a --actor --write", "usage:bad_option"}, {"list --token=SYNTHETIC", "usage:bad_option"}, {"profile security-analysis --write", "refused:profile_cannot_write"},
	} {
		_, err := run(strings.Fields(x.args)...)
		equal(t, kindCode(err), x.code)
		if strings.Contains(err.Error(), "SYNTHETIC") {
			t.Error("the error shows an option")
		}
	}
	equal(t, must(run("cancel", "--actor=actor.owner", "task.a"))(t)["terminal_reason"], "cancelled")
	shown := must(run("show", "task.a"))(t)
	equal(t, []any{len(shown["events"].([]any)), shown["rolled_back"], shown["candidate"]}, []any{2, nil, nil})
	equal(t, must(run("list"))(t)["tasks"], []any{doc{"id": "task.a", "state": Expired, "profile": writer.Role, "reason": "cancelled"}})
	equal(t, must(run("profile", "code-analysis"))(t)["profile"], "repository-analyst")
}

func TestABackupOfEveryStoreDoesNotHoldTheAnchor(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	home := filepath.Join(dir, "home")
	for _, bad := range []string{home, filepath.Join(home, "receipts"), dir} {
		fails[string](t, "anchor_inside_private_state")(AnchorFile("tasks", variables("DSI_HOME", home, "DSI_ANCHOR_DIR", bad)))
	}
	run, env := cli(t, home)
	must(run("list"))(t)
	propose(t, home, env)
	backup := filepath.Join(dir, "backup")
	check(t, os.CopyFS(backup, os.DirFS(home)))
	must(run("cancel", "task.a", "--actor", "actor.owner"))(t)
	check(t, os.RemoveAll(home))
	check(t, os.CopyFS(home, os.DirFS(backup)))
	list := must(run("list"))(t)
	equal(t, list["tasks"].([]any)[0].(map[string]any)["state"], Proposed)
	back := list["rolled_back"].(map[string]any)
	if back["anchor"].(map[string]any)["generation"].(float64) <= back["restored"].(map[string]any)["generation"].(float64) {
		t.Error("the restored store is not older")
	}
	_, err := run("cancel", "task.a", "--actor", "actor.owner")
	refused(t, err, "store_rolled_back")
}
