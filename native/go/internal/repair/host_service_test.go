//go:build authority

package repair

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Under the name "signer" the test program holds the keys of the synthetic actors.
func TestMain(m *testing.M) {
	if filepath.Base(os.Args[0]) == "signer" {
		if servicetest.Signer() != nil {
			os.Exit(1)
		}
		return
	}
	os.Exit(m.Run())
}

// The command as an operator runs it: the host names the real authority and a program that signs, and nothing else changes.
func TestTheCommandUsesTheAuthorityOfItsHost(t *testing.T) {
	t.Parallel()
	node(t)
	w := servicetest.New(t, bothRoles)
	f := seeded(t, nil, nil, nil)
	regression, signer := filepath.Join(t.TempDir(), "narrative.test.txt"), filepath.Join(t.TempDir(), "signer")
	self, err := os.Executable()
	for _, err := range []error{err, os.WriteFile(regression, []byte(regressionTest), 0o600), os.Symlink(self, signer)} {
		if err != nil {
			t.Fatal(err)
		}
	}
	actors := map[string]bridge.Actor{"lead": servicetest.Host, "writer": servicetest.Writer, "verifier": servicetest.Verifier, "security": servicetest.Security}
	call := func(file string) (int, any, error) {
		home := filepath.Join(t.TempDir(), "home")
		if err := os.Mkdir(home, 0o700); err != nil {
			t.Fatal(err)
		}
		env := func(k string) string {
			return map[string]string{"DSI_HOME": home, "PATH": os.Getenv("PATH"), bridge.HostVariable: file}[k]
		}
		var out bytes.Buffer
		code, err := Command.Run(t.Context(), []string{"--repo", f.dir, "--name", f.Name, "--base", f.base, "--good", f.good, "--test", f.TestFile, "--regression", regression, "--write", "src/", "--write", "test/"},
			wire.IO{Out: &out, Err: &out, Env: env})
		if err != nil {
			return wire.ExitCode(err), nil, err
		}
		v, err := wire.Parse(out.Bytes())
		if err != nil {
			t.Fatal(err)
		}
		return code, v.(map[string]any)["status"], nil
	}
	missing := map[string]bridge.Actor{"lead": servicetest.Host, "writer": servicetest.Writer}
	_, _, err = call(w.HostFile(signer, 123, missing))
	wantCode(t, err, "authority_host_not_valid")
	_, _, err = call(w.HostFile(signer+".gone", 123, actors))
	wantCode(t, err, "authority_host_program_not_found")
	file := w.HostFile(signer, 123, actors)
	code, status, err := call(file)
	if err != nil {
		t.Fatal(wire.Line(err))
	}
	same(t, "verified", []any{code, status, err}, []any{0, "verified", nil})
	w.Halt()
	_, _, err = call(file)
	wantCode(t, err, "halted")
}
