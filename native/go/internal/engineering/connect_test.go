package engineering_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var memoryQuery = planning.MemoryQuery{Repo: evaluation.Name, AsOf: asOf}

// connected is a configuration with a service and a pinned release.
func connected(t *testing.T, change func(o, service object, dir string)) (*SourcesConfig, error) {
	t.Helper()
	return configured(t, func(o object, dir string) {
		program := func(name string) string {
			f := filepath.Join(dir, name)
			if err := os.WriteFile(f, []byte("#!/bin/sh\n"), 0o700); err != nil {
				t.Fatal(err)
			}
			return f
		}
		s := object{"program": program("dsi-intelligence"), "git": program("git"), "timeout_ms": 5000, "calls": 2}
		o["pin"], o["service"] = object{"generation": 1, "manifest_sha256": strings.Repeat("a", 64)}, s
		if change != nil {
			change(o, s, dir)
		}
	})
}

func TestAnOlderServiceStopsTheWork(t *testing.T) {
	t.Parallel()
	r := researchFor(t)
	missing := func(any) (any, error) { return nil, wire.Fail(wire.Usage, "unknown_command") }
	s := OpenSources(must[*SourcesConfig](t)(connected(t, nil)), service{MethodSearch: missing, MethodResolve: missing, MethodMemory: missing}, at(asOf))
	_, err := s.Collect(t.Context(), r.about())
	hasCode(t, err, "service_method_missing")
	_, err = s.Memory().Lookup(t.Context(), memoryQuery)
	hasCode(t, err, "service_method_missing")
}

func TestThePinnedReleaseIsTheOnlyOne(t *testing.T) {
	t.Parallel()
	r := researchFor(t)
	c := must[*SourcesConfig](t)(connected(t, nil))
	if e := must[*Evidence](t)(OpenSources(c, r.lib.service(), at(asOf)).Collect(t.Context(), r.about())); !e.Known || *e.Release != *c.Pin {
		t.Error(text(e))
	}
	c.Pin.Generation = 2
	_, err := OpenSources(c, r.lib.service(), at(asOf)).Collect(t.Context(), r.about())
	hasCode(t, err, "release_mismatch")
	// "Nothing found" in another release says nothing about this one.
	r.lib.search = func(a object, _ int) {
		a["status"], a["code"], a["passages"] = "refused", "insufficient_evidence", []any{}
	}
	_, err = OpenSources(c, r.lib.service(), at(asOf)).Collect(t.Context(), r.about())
	hasCode(t, err, "release_mismatch")
}

func TestTheServicePartOfAConfigurationIsStrict(t *testing.T) {
	t.Parallel()
	set := func(k string, v any) func(o, s object, _ string) {
		return func(_, s object, _ string) { s[k] = v }
	}
	for i, x := range []struct {
		change func(o, s object, dir string)
		code   string
	}{
		{set("env", object{"A": "b"}), "sources_not_valid"},
		{func(_, s object, _ string) { delete(s, "git") }, "sources_not_valid"},
		{func(o, _ object, _ string) { o["service"] = nil }, "sources_not_valid"},
		{set("program", "dsi-intelligence"), "service_program_not_found"},
		{func(_, s object, dir string) { s["program"] = dir }, "service_program_not_found"},
		{func(o, s object, _ string) { s["program"] = o["exclusions"] }, "service_program_not_found"},
		{func(_, s object, dir string) { s["program"] = dir + "/../" + filepath.Base(dir) + "/git" }, "service_program_not_found"},
		{func(_, s object, _ string) { s["git"] = s["program"] }, "service_program_not_found"},
		{set("timeout_ms", 0), "sources_not_valid"}, {set("timeout_ms", 1<<40), "sources_not_valid"}, {set("timeout_ms", "5000"), "sources_not_valid"},
		{set("calls", 0), "sources_not_valid"}, {set("calls", 17), "sources_not_valid"},
		{set("knowledge", "knowledge.json"), "sources_not_valid"},
		{func(o, _ object, _ string) { o["pin"] = "latest" }, "sources_not_valid"},
		{func(o, _ object, _ string) { o["pin"].(object)["generation"] = 0 }, "sources_not_valid"},
		{func(o, _ object, _ string) { o["pin"].(object)["manifest_sha256"] = "latest" }, "sources_not_valid"},
	} {
		if _, err := connected(t, x.change); err == nil || wire.CodeOf(err) != x.code {
			t.Errorf("%d: %v, want %s", i, err, x.code)
		}
	}
	c := must[*SourcesConfig](t)(connected(t, nil))
	home := t.TempDir()
	env := func(dir string) wire.Env { return func(string) string { return dir } }
	none := func(telemetry.Call) {}
	if caller, err := c.Connect(env(home), at(asOf), none); err != nil || caller == nil {
		t.Error(caller, err)
	}
	if err := os.Mkdir(filepath.Join(home, ".git"), 0o700); err != nil {
		t.Fatal(err)
	}
	_, err := c.Connect(env(filepath.Join(home, "state")), at(asOf), none)
	hasCode(t, err, "state_dir_inside_checkout")
	c.Service = nil
	if caller, err := c.Connect(env(home), at(asOf), none); err != nil || caller != nil {
		t.Error(caller, err)
	}
}

// The process gets nothing of our own environment, and the service is not told how it was started.
func TestTheProgramGetsOnlyItsOwnEnvironment(t *testing.T) {
	const name = "DSI_TEST_PRIVATE"
	t.Setenv(name, "private words")
	dir := t.TempDir()
	c := must[*SourcesConfig](t)(connected(t, func(_, s object, _ string) {
		script := "#!/bin/sh\nenv > " + dir + "/env\nprintf '%s\\n' \"$@\" > " + dir + "/args\npwd > " + dir + "/cwd\ncat > " + dir + "/in\n"
		if err := os.WriteFile(s["program"].(string), []byte(script), 0o700); err != nil {
			t.Fatal(err)
		}
		s["git"] = "/usr/bin/git"
	}))
	caller := must[bridge.Caller](t)(c.Connect(func(string) string { return dir }, at(asOf), func(telemetry.Call) {}))
	_, err := OpenSources(c, caller, at(asOf)).Memory().Lookup(t.Context(), memoryQuery)
	hasCode(t, err, "peer_gave_no_answer")
	read := func(f string) string { b, _ := os.ReadFile(filepath.Join(dir, f)); return string(b) }
	if e := read("env"); strings.Contains(e, name) || !strings.Contains(e, "DSI_HOME="+dir+"\n") || !strings.Contains(e, "PATH=/usr/bin\n") {
		t.Error(e)
	}
	if read("args") != "serve\n" || read("cwd") != "/\n" || strings.Contains(read("in"), c.Service.Program) || !strings.Contains(read("in"), c.Exclusions) {
		t.Error(read("args"), read("cwd"), read("in"))
	}
}
