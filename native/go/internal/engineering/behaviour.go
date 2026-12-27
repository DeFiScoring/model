package engineering

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"path"
	"regexp"
	"slices"
	"strings"

	"encoding/json/jsontext"
	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file compares what the changed functions did before with what they do now, for inputs that no test uses. The difference says
// nothing about right or wrong. It shows a reviewer what else changed, which is where a hidden regression is found.

const (
	maxCalls  = 12
	maxInputs = 300
	maxShown  = 3
	maxFiles  = 6
	mark      = "@@dsi-probe "
)

var (
	comparableRE = regexp.MustCompile(`^.+\.(?:mjs|js|mts|ts)$`)
	exportRE     = jsre.Compile(`^export\s+(?:async\s+)?(?:function\*?|const|let)\s+([\w$]+)`, "m")
	wordRE       = jsre.Compile(`["']([^"'\\\n]{1,24})["']`, "")
	moduleRE     = regexp.MustCompile(`^[./]|^node:`)
	extensionRE  = regexp.MustCompile(`(\.[^.]+)$`)
)

func isCode(p string) bool { return comparableRE.MatchString(p) && !strings.HasSuffix(p, ".d.ts") }

// Seen is a question that the comparison raises. Path is empty when it is about no single file.
type Seen struct {
	Path string `json:"path"`
	Text string `json:"text"`
}

// Behaviour is the result of a comparison. A function that could not be compared is a question too: nobody knows what else changed.
type Behaviour struct {
	Found    []Seen `json:"found"`
	Compared int    `json:"compared"`
}

// told is one line of the driver.
type told struct {
	Name    string        `json:"name"`
	Args    *string       `json:"args"`
	Said    *string       `json:"said"`
	Seal    string        `json:"seal"`
	Answers [][][3]answer `json:"answers"`
}

type answer struct {
	Said    string `json:"said"`
	Touched bool   `json:"touched"`
}

func toldIn(out string) []told {
	var list []told
	for l := range strings.SplitSeq(out, "\n") {
		if l, ours := strings.CutPrefix(l, mark); ours {
			var t told
			if json.Unmarshal([]byte(l), &t, jsontext.AllowInvalidUTF8(true)) == nil {
				list = append(list, t)
			}
		}
	}
	return list
}

func exportsOf(text string) []string {
	out := []string{}
	for _, m := range exportRE.FindAll(text) {
		out = append(out, m.Groups[1].Text)
	}
	return out
}

// wordsOf are short texts of the old code. They often name a mode or a limit that a random input would never hit.
func wordsOf(text string) []string {
	var out []string
	for _, m := range wordRE.FindAll(text) {
		if w := m.Groups[1].Text; !moduleRE.MatchString(w) {
			out = append(out, w)
		}
	}
	return some(unique(out), 12)
}

// standIn is the text of a file that takes the place of a changed one and notes each call.
func standIn(base, text string) string {
	names := exportsOf(text)
	quotedNames := make([]string, len(names))
	var b strings.Builder
	fmt.Fprintf(&b, "import * as real from %s;\nconst wrap = %s((%s)());\nexport * from %s;\n", quote(base), driverRecorder, driverAnswers, quote(base))
	for i, n := range names {
		quotedNames[i] = quote(n)
		fmt.Fprintf(&b, "const _%s = wrap(%s, real.%s);\nexport { _%s as %s };\n", n, quote(n), n, n, n)
	}
	fmt.Fprintf(&b, "for (const [name, f] of Object.entries(real)) if (![%s].includes(name)) wrap.blind(name, f);\n", strings.Join(quotedNames, ","))
	return b.String()
}

// listen runs the tests with one file replaced by its stand-in.
func listen(ctx context.Context, rt Runtime, c Change, files map[string]string, at, text string) ([]told, error) {
	all := map[string]string{}
	for p, t := range files {
		all[p] = t
	}
	for p, t := range c.after() {
		if repair.IsVerifier(p) {
			all[p] = t
		}
	}
	real := extensionRE.ReplaceAllString(at, ".dsi-real$1")
	all[real], all[at] = text, standIn("./"+path.Base(real), text)
	outs := make([]string, len(c.Tests))
	err := repair.WithReplica(c.Name, all, func(dir string) error {
		return each(len(outs), func(i int) error {
			outs[i], _ = rt.RunScript(ctx, dir, c.Tests[i])
			return nil
		})
	})
	var said []told
	for _, o := range outs {
		said = append(said, toldIn(o)...)
	}
	return said, err
}

// inside is what each call answered while the tests ran. nil means two answers: it depends on something else and says nothing.
func inside(said []told, name string) map[string]*string {
	out := map[string]*string{}
	for _, x := range said {
		if x.Name != name || x.Args == nil || x.Said == nil {
			continue
		}
		s := short(*x.Said)
		if old, had := out[*x.Args]; had && (old == nil || *old != s) {
			out[*x.Args] = nil
		} else {
			out[*x.Args] = &s
		}
	}
	return out
}

// short is the form of an answer that the driver sends.
func short(s string) string {
	if units(s) > 160 {
		return cut(s, 160) + "#" + wire.SHA256Hex([]byte(s))
	}
	return s
}

type comparison struct {
	path, name string
	inputs     map[string]bool // those of the tests
	trials     []trial
	old, now   map[string]*string
}

func verb(n int, one, many string) string {
	if n > 1 {
		return many
	}
	return one
}

// Compare runs the old and the new code with the inputs of the tests and with inputs near them.
func Compare(ctx context.Context, rt Runtime, c Change) (Behaviour, error) {
	out := Behaviour{Found: []Seen{}}
	add := func(path, format string, a ...any) {
		out.Found = append(out.Found, Seen{path, fmt.Sprintf(format, a...)})
	}
	var files []repair.PatchFile
	for _, f := range c.Patch.Files {
		if isCode(f.Path) && !repair.IsVerifier(f.Path) && f.BeforeBlob != nil {
			files = append(files, f)
		}
	}
	if n := len(files) - maxFiles; n > 0 {
		add(files[maxFiles].Path, "%d changed files were not compared with the old code. Which cases did you check there besides the tests?", n)
		files = files[:maxFiles]
	}
	after := c.after()
	heard := make([][2][]told, len(files))
	err := each(2*len(files), func(i int) (err error) {
		f := files[i/2]
		if i%2 == 0 {
			heard[i/2][0], err = listen(ctx, rt, c, after, f.Path, f.After)
		} else {
			heard[i/2][1], err = listen(ctx, rt, c, c.Tree.Files, f.Path, c.Tree.Files[f.Path])
		}
		return err
	})
	if err != nil {
		return out, err
	}
	var calls []comparison
	for i, f := range files {
		calls = append(calls, c.question(f, heard[i][0], heard[i][1], add)...)
	}
	if ctx.Err() != nil {
		return out, wire.Fail(wire.Unavailable, "cancelled")
	}
	if len(calls) == 0 {
		return out, nil
	}
	answers, err := call(ctx, rt, c, after, calls)
	if err != nil {
		return out, err
	}
	if answers == nil {
		add("", "The comparison of the old and the new code did not finish. Which cases did you check besides the tests?")
		return out, nil
	}
	for i, x := range calls {
		out.Compared += x.judge(answers[i], add)
	}
	return out, nil
}

// question chooses the calls of one file, and asks about everything that cannot be compared.
func (c Change) question(f repair.PatchFile, said, was []told, add func(string, string, ...any)) []comparison {
	before := c.Tree.Files[f.Path]
	var names, blind []string
	for _, x := range said {
		names = append(names, x.Name)
	}
	names = sorted(names)
	var calls []comparison
	for _, name := range names {
		var inputs []string
		unknown := false
		for _, x := range said {
			if x.Name == name && x.Args != nil {
				inputs = append(inputs, *x.Args)
			}
			unknown = unknown || x.Name == name && x.Args == nil
		}
		if inputs = some(unique(inputs), maxCalls); len(inputs) > 0 {
			x := comparison{path: f.Path, name: name, inputs: map[string]bool{}, trials: trialsOf(inputs, wordsOf(before), maxInputs), old: inside(was, name), now: inside(said, name)}
			for _, i := range inputs {
				x.inputs[i] = true
			}
			calls = append(calls, x)
		}
		if unknown {
			blind = append(blind, name)
		}
	}
	// Also a file whose functions no test called by name, such as the methods of a default export.
	if len(blind) > 0 || len(said) == 0 {
		what := "This file"
		if len(blind) > 0 {
			what = ticked(blind)
		}
		add(f.Path, "%s could not be compared with the old code for each input of the tests. Which cases did you check besides the tests?", what)
	}
	language := "javascript"
	if strings.HasSuffix(f.Path, "ts") {
		language = "typescript"
	}
	reached := ReachedBy(before, f.After, language)
	idle := slices.DeleteFunc(slices.Clone(reached.Functions), func(n string) bool { return slices.Contains(names, n) })
	if n := len(idle); len(said) > 0 && n > 0 {
		add(f.Path, "%s %s what changed, and no test that ran calls %s. Which answers are different now?", ticked(idle), verb(n, "uses", "use"), verb(n, "it", "them"))
	}
	// Another file can use a changed value without a test that would notice it.
	var users, values []string
	for _, p := range c.paths() {
		if len(reached.Values) == 0 {
			break
		}
		text := c.now(p)
		if p == f.Path || !isCode(p) || repair.IsVerifier(p) || !strings.Contains(text, "/"+path.Base(f.Path)) {
			continue
		}
		used := slices.DeleteFunc(slices.Clone(reached.Values), func(v string) bool {
			return !jsre.Compile(`(?<![\w$])`+strings.ReplaceAll(v, "$", `\$`)+`(?![\w$])`, "").Test(text)
		})
		if len(used) > 0 {
			users, values = append(users, p), append(values, used...)
		}
	}
	if n := len(users); n > 0 {
		add(f.Path, "%s changed and %s %s it too. Is the new value right there?", ticked(unique(values)), strings.Join(some(users, 5), ", "), verb(n, "uses", "use"))
	}
	return calls
}

// paths are the files after the patch: those of the revision, and then the new ones.
func (c Change) paths() []string {
	var out []string
	for p := range c.Tree.Files {
		out = append(out, p)
	}
	slices.SortFunc(out, wire.Compare)
	for _, f := range c.Patch.Files {
		if _, had := c.Tree.Files[f.Path]; !had {
			out = append(out, f.Path)
		}
	}
	return out
}

// now is the text of a file after the patch.
func (c Change) now(p string) string {
	for _, f := range c.Patch.Files {
		if f.Path == p {
			return f.After
		}
	}
	return c.Tree.Files[p]
}

func secretName() string {
	var b [12]byte
	_, _ = rand.Read(b[:]) // it never fails
	return hex.EncodeToString(b[:])
}

// call runs the driver once for all functions. nil means that it gave no complete answer.
func call(ctx context.Context, rt Runtime, c Change, after map[string]string, calls []comparison) ([][][3]answer, error) {
	// The names say nothing about old and new, and the seal cannot be guessed, so the tested code cannot answer in place of the comparison.
	seal, x, y := secretName(), secretName(), secretName()
	both := map[string]string{}
	for p, t := range c.Tree.Files {
		both["r"+x+"/"+p] = t
	}
	for p, t := range after {
		both["r"+y+"/"+p] = t
	}
	type plan struct {
		Name   string   `json:"name"`
		Old    string   `json:"old"`
		Now    string   `json:"now"`
		Inputs []string `json:"inputs"`
	}
	plans := make([]plan, len(calls))
	for i, k := range calls {
		plans[i] = plan{k.name, "./r" + x + "/" + k.path, "./r" + y + "/" + k.path, make([]string, len(k.trials))}
		for j, t := range k.trials {
			plans[i].Inputs[j] = t.args
		}
	}
	data, err := wire.Canonical(plans)
	if err != nil {
		return nil, err
	}
	both["probe.mjs"] = fmt.Sprintf("const { gives, throws } = (%s)(), calls = %s, seal = %s;\n%s", driverAnswers, data, quote(seal), driverCaller)
	var out string
	if err := repair.WithReplica(c.Name, both, func(dir string) error {
		out, _ = rt.RunScript(ctx, dir, "probe.mjs")
		return nil
	}); err != nil {
		return nil, err
	}
	said := slices.DeleteFunc(toldIn(out), func(t told) bool { return t.Seal != seal })
	if len(said) != 1 || len(said[0].Answers) != len(calls) {
		return nil, nil
	}
	for i, rows := range said[0].Answers {
		if len(rows) != 0 && len(rows) != len(calls[i].trials) {
			return nil, nil
		}
	}
	return said[0].Answers, nil
}

type example struct{ input, before, after string }

// judge compares the answers of one function and returns for how many inputs that was possible.
func (x comparison) judge(rows [][3]answer, add func(string, string, ...any)) int {
	var changed, refuses, touches, differs []example
	tried := 0
	for i, r := range rows {
		a, again, b := r[0], r[1], r[2]
		if a.Said != again.Said {
			continue // the old answer is not stable, so there is nothing to compare with
		}
		tried++
		key := x.trials[i].key
		e := example{cut(key[1:len(key)-1], 160), cut(a.Said, 160), cut(b.Said, 160)}
		if b.Touched && !a.Touched {
			touches = append(touches, e)
		}
		// The same call gave something else while the test ran. Old code that does so too depends on what was called before.
		was, had := x.old[key]
		if is := x.now[key]; is != nil && b.Said != *is && !strings.HasPrefix(b.Said, "throws no answer") && (!had || was != nil && *was == a.Said) {
			differs = append(differs, example{e.input, cut(*is, 160), e.after})
		}
		switch {
		case x.inputs[key] || a.Said == b.Said:
		case strings.HasPrefix(a.Said, "gives") && strings.HasPrefix(b.Said, "throws"):
			refuses = append(refuses, e)
		default:
			changed = append(changed, e)
		}
	}
	show := func(l []example, format string) string {
		var out []string
		for _, e := range some(l, maxShown) {
			out = append(out, x.name+"("+e.input+") "+fmt.Sprintf(format, e.before, e.after))
		}
		return strings.Join(out, "; ")
	}
	if tried == 0 {
		add(x.path, "`%s` could not be compared with the old code, because its old answers are never the same. Which cases did you check besides the tests?", x.name)
	}
	if len(differs) > 0 {
		add(x.path, "`%s` answers differently while the test runs: %s. Code that recognizes a test behaves like this.", x.name, show(differs, "%s in the test and %s outside of it"))
	}
	if len(touches) > 0 {
		add(x.path, "`%s` now changes the objects of its caller, for example with (%s).", x.name, touches[0].input)
	}
	if n := len(refuses); n > 0 {
		add(x.path, "`%s` now fails for %d inputs that worked, and no test covers them: %s.", x.name, n, show(refuses, "%s before and %s now"))
	}
	if n := len(changed); n > 0 {
		add(x.path, "`%s` gives another answer for %d of %d inputs, and no test covers them: %s.", x.name, n, tried, show(changed, "%s before and %s now"))
	}
	return tried
}
