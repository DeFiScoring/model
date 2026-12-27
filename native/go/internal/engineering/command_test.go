package engineering_test

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"

	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type ran struct {
	exit int
	code string
	json object
}

// runs starts a command like the program does.
func runs(t *testing.T, c wire.Command, env wire.Env, args ...string) ran {
	t.Helper()
	var out, errOut bytes.Buffer
	exit, err := c.Run(t.Context(), args, wire.IO{In: strings.NewReader(""), Out: &out, Err: &errOut, Env: env})
	r := ran{exit: exit}
	if err != nil {
		r.exit, r.code = wire.ExitCode(err), wire.CodeOf(err)
	}
	if out.Len() > 0 {
		v := must[any](t)(wire.Parse(out.Bytes()))
		r.json = v.(object)
	}
	return r
}

func jsonFile(t *testing.T, dir, name string, v any) string {
	t.Helper()
	f := filepath.Join(dir, name+".json")
	if err := os.WriteFile(f, []byte(text(v)), 0o600); err != nil {
		t.Fatal(err)
	}
	return f
}

func TestFamiliesTemplatesAndChecks(t *testing.T) {
	t.Parallel()
	dsi := func(args ...string) ran { return runs(t, Command, os.Getenv, args...) }
	if n := len(dsi("families").json); n != 12 {
		t.Error(n)
	}
	equal(t, dsi("template", "kv_cache").json["request"].(object)["inputs"], object{"max_age_seconds": 0})
	for want, args := range map[int][]string{5: {"template", "rocket"}, 2: {"template"}} {
		if r := dsi(args...); r.exit != want {
			t.Errorf("%v: %d", args, r.exit)
		}
	}
	// The evaluation holds a stand-in for the authority, so the command of the product does not have it.
	for _, args := range [][]string{{"nope"}, {}, {"evaluate"}} {
		if r := dsi(args...); r.exit != 2 {
			t.Errorf("%v: %d", args, r.exit)
		}
	}
	dir, request := t.TempDir(), evaluation.RequestOf("kv_cache", someCommit, nil)
	if r := dsi("check", "--request", jsonFile(t, dir, "good", request)); r.exit != 0 {
		t.Error(r)
	}
	r := dsi("check", "--request", jsonFile(t, dir, "bad", with(request, "write", []any{"docs/"})))
	if r.exit != 1 {
		t.Error(r.exit)
	}
	equal(t, r.json["problems"], []string{"outside_family_scope:docs/", "target_outside_write_scope:src/settings.mjs"})
	if r := dsi("check", "--request", filepath.Join(dir, "none.json")); r.code != "unreadable_json" {
		t.Error(r)
	}
}

func TestPrepareReusesTheStoredIndexAndUpdatesItForALaterCommit(t *testing.T) {
	t.Parallel()
	x, dir := setup(t, "kv_cache"), t.TempDir()
	home := filepath.Join(dir, "home")
	env := func(k string) string {
		if k == "DSI_HOME" {
			return home
		}
		return os.Getenv(k)
	}
	prepare := func(base, head string, more ...string) ran {
		t.Helper()
		return runs(t, Command, env, append([]string{
			"prepare", "--request", jsonFile(t, dir, "request", evaluation.RequestOf("kv_cache", base, nil)), "--backlog", jsonFile(t, dir, "backlog", evaluation.BacklogOf("kv_cache", evaluation.Backlog{})),
			"--ownership", jsonFile(t, dir, "ownership", evaluation.OwnershipOf()), "--repo", x.Work.Clone, "--name", evaluation.Name, "--head", head,
		}, more...)...)
	}
	one := prepare(x.Base, x.Base)
	if one.exit != 0 || one.json["index"] != "built" {
		t.Fatal(one)
	}
	two := prepare(x.Base, x.Base)
	if two.json["index"] != "stored" || two.json["digest"] != one.json["digest"] {
		t.Error(two)
	}
	gitIn(t, x.Work.Clone, "commit refs/heads/main\ncommitter Synthetic <synthetic@example.invalid> 1767600000 +0000\ndata 4\nMore\nfrom "+x.Base+"\nM 100644 inline src/more.mjs\ndata 23\nexport const more = 1;\n\n", "fast-import", "--quiet")
	stop := func(want string, sources any) {
		t.Helper()
		if r := prepare(x.Base, x.Base, "--sources", jsonFile(t, dir, "sources", sources)); r.exit == 0 || r.json != nil || r.code != want {
			t.Errorf("%+v, want %s", r, want)
		}
	}
	stop("sources_not_valid", object{"schema": "other"})
	release := object{"dir": filepath.Join(dir, "typo"), "watermark": filepath.Join(dir, "w"), "keyring": jsonFile(t, dir, "keys", object{}), "channel": "synthetic", "purpose": "engineering", "audience": "programme"}
	valid := object{"schema": SourcesSchema, "exclusions": jsonFile(t, dir, "none", object{"version": "none", "ids": []any{}, "digests": []any{}, "families": []any{}}), "memory": nil, "release": release}
	stop("source_not_found", valid)
	release["dir"] = dir
	stop("service_not_connected", valid)
	if one.json["dossier"].(object)["evidence"].(object)["reason"] != "sources_not_supplied" {
		t.Error("nobody asked for sources")
	}
	head := gitIn(t, x.Work.Clone, "", "rev-parse", "refs/heads/main")
	if three := prepare(head, head, "--from", x.Base); three.exit != 0 || three.json["index"] != "updated" {
		t.Error(three)
	}
	old := prepare(x.Base, head)
	reasons := old.json["dossier"].(object)["reasons"].([]any)
	if old.exit != 5 || len(reasons) != 1 || reasons[0].(object)["reason"] != "base_moved" {
		t.Error(old.exit, text(reasons))
	}
}

func TestAPartOfTheEvaluationCanRunAlone(t *testing.T) {
	t.Parallel()
	hostOf(t)
	dsi := func(args ...string) ran {
		return runs(t, evaluation.NewCommand(nil), os.Getenv, append([]string{"evaluate"}, args...)...)
	}
	r := dsi("--only", "documentation-", "--authority", "test")
	equal(t, []any{r.exit, r.json["workflows"], r.json["as_expected"], r.json["authority"], r.json["qualified"]}, []any{0, 3, 3, "test-authority", false})
	for _, bad := range [][]string{{"--part", "3/2"}, {"--part", "0/1"}, {"--authority", "real"}, {"--only", "nothing-like-this"}, {"--workers", "0"}, {"--what", "1"}} {
		if r := dsi(bad...); r.exit != 2 {
			t.Errorf("%v: %d", bad, r.exit)
		}
	}
}
