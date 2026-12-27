package engineering

import (
	"context"
	"flag"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// CommandName is the name of the command.
const CommandName = "engineer"

// Command is the engineer command. A request with --sources is refused when the file does not say how to reach the service. It has no evaluation, because that needs the
// stand-in authority, which no program may hold. The evaluation package has the complete command for exercises.
var Command = NewCommand(nil)

// NewCommand returns the engineer command. The file of --sources says how to reach the Python services that look up approved sources.
// Without that part, caller reaches them, or is nil.
func NewCommand(caller bridge.Caller) wire.Command {
	return wire.Command{
		Name:    CommandName,
		Summary: "From an issue to a checked request: engineer families | template FAMILY | check --request FILE | prepare --request FILE --backlog FILE --ownership FILE --repo DIR --name example/NAME --head REV [--from REV] [--sources FILE]",
		Run: func(ctx context.Context, args []string, out wire.IO) (int, error) {
			if len(args) == 0 {
				args = []string{""}
			}
			switch args[0] {
			case "families":
				return listFamilies(args[1:], out)
			case "template":
				return printTemplate(args[1:], out)
			case "check":
				return checkRequest(args[1:], out)
			case "prepare":
				return prepareRequest(ctx, args[1:], out, caller)
			}
			return 0, wire.Fail(wire.Usage, "expected_families_template_check_or_prepare")
		},
	}
}

// Print writes a value as JSON for people and returns the exit code.
func Print(out wire.IO, v any, code int) (int, error) {
	b, err := wire.Pretty(v)
	if err != nil {
		return 0, err
	}
	if _, err := out.Out.Write(b); err != nil {
		return 0, wire.Fail(wire.Unavailable, "output_not_writable")
	}
	return code, nil
}

// Flags reads options that all take one text.
func Flags(args []string, names ...string) (map[string]string, error) {
	flags := flag.NewFlagSet(CommandName, flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	given := map[string]*string{}
	for _, n := range names {
		given[n] = flags.String(n, "", "")
	}
	if flags.Parse(args) != nil || flags.NArg() > 0 {
		return nil, wire.Fail(wire.Usage, "invalid_arguments")
	}
	out := map[string]string{}
	flags.Visit(func(f *flag.Flag) { out[f.Name] = *given[f.Name] })
	return out, nil
}

// FindNode finds Node in the absolute directories of PATH. The current directory is never one of them.
func FindNode(env wire.Env) (string, error) {
	for _, dir := range filepath.SplitList(env("PATH")) {
		p := filepath.Join(dir, "node")
		if s, err := os.Stat(p); filepath.IsAbs(dir) && err == nil && s.Mode().IsRegular() && s.Mode()&0o111 != 0 {
			return p, nil
		}
	}
	return "", wire.Fail(wire.Unavailable, "runtime_not_found", "node")
}

func listFamilies(args []string, out wire.IO) (int, error) {
	if len(args) > 0 {
		return 0, wire.Fail(wire.Usage, "invalid_arguments")
	}
	all := object{}
	for _, id := range FamilyIDs {
		f, err := FamilyOf(id)
		if err != nil {
			return 0, err
		}
		all[id] = object{"label": f.Label, "inputs": f.Inputs, "cases": f.Cases, "checks": f.Checks}
	}
	return Print(out, all, 0)
}

func printTemplate(args []string, out wire.IO) (int, error) {
	if len(args) != 1 || args[0] == "" || strings.HasPrefix(args[0], "-") {
		return 0, wire.Fail(wire.Usage, "one_family_required", strings.Join(FamilyIDs, ", "))
	}
	t, err := NewTemplate(args[0])
	if err != nil {
		return 0, err
	}
	return Print(out, t, 0)
}

// file reads a JSON file of the user. A repeated key and data after the value are refused.
func file(given map[string]string, what string) ([]byte, any, error) {
	if given[what] == "" {
		return nil, nil, wire.Fail(wire.Usage, what+"_required")
	}
	b, err := os.ReadFile(given[what])
	if err == nil {
		var v any
		if v, err = wire.Parse(b); err == nil {
			return b, v, nil
		}
	}
	return nil, nil, wire.Fail(wire.Usage, "unreadable_json", "--"+what)
}

func checkRequest(args []string, out wire.IO) (int, error) {
	o, err := Flags(args, "request")
	if err != nil {
		return 0, err
	}
	_, v, err := file(o, "request")
	if err != nil {
		return 0, err
	}
	problems, err := RequestProblems(v)
	if err != nil {
		return 0, err
	}
	if len(problems) == 0 {
		r, err := NewRequest(v)
		if err != nil {
			return 0, err
		}
		for _, p := range r.ScopeProblems() {
			problems = append(problems, p.String())
		}
	}
	var family any
	if r, ok := v.(object); ok {
		family = r["family"]
	}
	code := 0
	if len(problems) > 0 {
		code = wire.Exit[wire.Failed]
	}
	return Print(out, object{"family": family, "problems": append([]string{}, problems...)}, code)
}

// indexFor is the index of a commit: from the store, from the index of an earlier commit, or new. It says which one it was.
func indexFor(ctx context.Context, repo gitread.Repo, name, commit, from string, env wire.Env) (*index.Built, string, error) {
	dir, err := wire.StoreDir("code-index", env)
	if err != nil {
		return nil, "", err
	}
	// An index that is missing, damaged or from other rules is only a reason to build a new one.
	if b, err := index.Load(dir, name, commit); err == nil {
		return b, "stored", nil
	}
	var old *index.Built
	if from != "" {
		earlier, err := repo.ResolveCommit(ctx, from)
		if err != nil {
			return nil, "", err
		}
		old, _ = index.Load(dir, name, earlier)
	}
	how, built := "built", (*index.Built)(nil)
	if old != nil {
		how = "updated"
		built, err = index.Update(ctx, old, repo, index.Options{Name: name, Rev: commit})
	} else {
		built, err = index.Build(ctx, repo, index.Options{Name: name, Rev: commit})
	}
	if err == nil {
		_, err = index.Save(dir, built)
	}
	return built, how, err
}

func prepareRequest(ctx context.Context, args []string, out wire.IO, caller bridge.Caller) (int, error) {
	o, err := Flags(args, "request", "backlog", "ownership", "repo", "name", "head", "from", "sources")
	if err != nil {
		return 0, err
	}
	for _, k := range []string{"repo", "name", "head"} {
		if o[k] == "" {
			return 0, wire.Fail(wire.Usage, "option_required", "--"+k)
		}
	}
	_, v, err := file(o, "request")
	if err != nil {
		return 0, err
	}
	w := Work{Clone: o["repo"], Name: o["name"]}
	if w.Request, err = NewRequest(v); err != nil {
		return 0, err
	}
	backlog, _, err := file(o, "backlog")
	if err != nil {
		return 0, err
	}
	if w.Backlog, err = planning.ReadInput(backlog); err != nil {
		return 0, err
	}
	ownership, _, err := file(o, "ownership")
	if err != nil {
		return 0, err
	}
	if w.Ownership, err = planning.ReadOwnership(ownership); err != nil {
		return 0, err
	}
	var sources *Sources
	if name, asked := o["sources"]; asked {
		b, err := os.ReadFile(name)
		if err != nil {
			return 0, wire.Fail(wire.Usage, "unreadable_json", "--sources")
		}
		config, err := ReadSources(b)
		if err != nil {
			return 0, err
		}
		now := func() int64 { return time.Now().UnixMilli() }
		if config.Service != nil {
			// One record for each call goes to the error stream, where the trace command can read it.
			if caller, err = config.Connect(out.Env, now, telemetry.LogCalls(slog.New(slog.NewJSONHandler(out.Err, nil)))); err != nil {
				return 0, err
			}
		}
		sources = OpenSources(config, caller, now)
	}
	repo := gitread.Repo{Dir: o["repo"]}
	commit, err := repo.ResolveCommit(ctx, w.Request.Base)
	if err != nil {
		return 0, err
	}
	if w.Head, err = repo.ResolveCommit(ctx, o["head"]); err != nil {
		return 0, err
	}
	built, how, err := indexFor(ctx, repo, w.Name, commit, o["from"], out.Env)
	if err != nil {
		return 0, err
	}
	w.Index = built
	snapshot, err := planning.Normalize(w.Backlog)
	if err != nil {
		return 0, err
	}
	about := About{Name: w.Name, Clone: w.Clone, Commit: commit, Targets: w.Request.Targets, AsOf: snapshot.ObservedAt}
	for _, x := range snapshot.Issues {
		if x.Number == w.Request.Issue {
			about.Title = x.Title
		}
	}
	if w.Evidence, err = sources.Collect(ctx, about); err != nil {
		return 0, err
	}
	w.Memory = sources.Memory()
	program, err := FindNode(out.Env)
	if err != nil {
		return 0, err
	}
	if w.Runtime, err = NewRuntime(ctx, program, &repair.Local{}, 4); err != nil {
		return 0, err
	}
	p, err := Prepare(ctx, w)
	if err != nil {
		return 0, err
	}
	code := 0
	if p.Dossier.Status != Ready {
		code = wire.Exit[wire.Abstained]
	}
	return Print(out, object{"digest": p.Digest, "index": how, "dossier": p.Dossier}, code)
}
