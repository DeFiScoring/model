package engineering

import (
	"cmp"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var (
	versionRE = regexp.MustCompile(`^(\d+)\.(\d+)\.(\d+)$`)
	rangeRE   = regexp.MustCompile(`^(\^|~|>=|<|)(\d+)(?:\.(\d+))?(?:\.(\d+))?$`)
)

// Fit says whether a version is inside a range. Unknown is never "fits".
type Fit int

// The answers of Satisfies.
const (
	FitUnknown Fit = iota
	FitNo
	FitYes
)

func fitOf(ok bool) Fit {
	if ok {
		return FitYes
	}
	return FitNo
}

// pointer is the JSON form: true, false or null.
func (f Fit) pointer() *bool {
	if f == FitUnknown {
		return nil
	}
	ok := f == FitYes
	return &ok
}

func number(s string) float64 { n, _ := strconv.ParseFloat(s, 64); return n }

// Satisfies reads the common forms of a range. A form that it does not know gives FitUnknown.
func Satisfies(version string, wanted any) Fit {
	v := versionRE.FindStringSubmatch(version)
	text, ok := wanted.(string)
	if v == nil || !ok {
		return FitUnknown
	}
	have := []float64{number(v[1]), number(v[2]), number(v[3])}
	answer := FitNo
	for part := range strings.SplitSeq(text, "||") {
		switch one(have, trim(part)) {
		case FitYes:
			return FitYes
		case FitUnknown:
			answer = FitUnknown
		}
	}
	return answer
}

func one(have []float64, part string) Fit {
	if part == "*" {
		return FitYes
	}
	m := rangeRE.FindStringSubmatch(part)
	if m == nil {
		return FitUnknown
	}
	at := []float64{number(m[2]), number(m[3]), number(m[4])}
	c := slices.Compare(have, at)
	same := 2
	switch {
	case m[1] == ">=":
		return fitOf(c >= 0)
	case m[1] == "<":
		return fitOf(c < 0)
	case m[1] == "" && m[4] != "":
		return fitOf(c == 0)
	case m[1] == "^" && at[0] == 0 && at[1] == 0:
		same = 3
	case m[1] == "^" && at[0] != 0, m[1] != "^" && m[3] == "":
		same = 1
	}
	return fitOf(c >= 0 && slices.Equal(have[:same], at[:same]))
}

// Upgrade is the change of one package that a request asks for.
type Upgrade struct{ Package, From, To string }

// Conflict is an installed package that does not clearly accept the new version. Fits is nil when nobody knows.
type Conflict struct {
	By    string `json:"by"`
	Range any    `json:"range"`
	Fits  *bool  `json:"fits"`
}

type object = map[string]any

func parseObject(files map[string]string, path string) object {
	text, ok := files[path]
	if !ok {
		return nil
	}
	v, err := wire.Parse([]byte(text))
	if err != nil {
		return nil
	}
	o, _ := v.(object)
	return o
}

// merged joins the lists of packages of a manifest. ok is false when one is no list.
func merged(m object, keys ...string) (object, bool) {
	out := object{}
	for _, k := range keys {
		switch x := m[k].(type) {
		case nil:
		case object:
			for n, v := range x {
				out[n] = v
			}
		default:
			return nil, false
		}
	}
	return out, true
}

// Conflicts asks the lock file whether another package would refuse the new version. It installs nothing and asks no registry.
func Conflicts(files map[string]string, up Upgrade) []Conflict {
	manifest := parseObject(files, "package.json")
	if v, err := wire.Parse([]byte(files["package.json"])); err == nil && manifest == nil {
		if _, list := v.([]any); list || v == nil {
			manifest = object{} // a manifest that names nothing
		}
	}
	if _, locked := files["package-lock.json"]; !locked && manifest != nil {
		// Without a lock file nobody knows what other packages ask for. When there is no other package, nothing can refuse.
		all, ok := merged(manifest, "dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
		if have, named := all[up.Package]; ok && named && len(all) == 1 && manifest["overrides"] == nil && manifest["workspaces"] == nil {
			if have == up.From {
				return []Conflict{}
			}
			fits := FitUnknown
			if Satisfies(up.From, have) != FitYes {
				fits = FitNo
			}
			return []Conflict{{"package.json", have, fits.pointer()}}
		}
	}
	lock := parseObject(files, "package-lock.json")
	direct, ok := merged(manifest, "dependencies", "devDependencies")
	if lock == nil || manifest == nil || !ok {
		return []Conflict{{By: "package-lock.json"}}
	}
	packages, _ := lock["packages"].(object)
	mine, _ := packages["node_modules/"+up.Package].(object)
	if _, named := direct[up.Package]; !named || mine["version"] != up.From {
		return []Conflict{{"package.json", mine["version"], FitNo.pointer()}}
	}
	type row struct {
		Conflict
		path string
	}
	rows := []row{}
	for path, x := range packages {
		if path == "" {
			continue
		}
		entry, _ := x.(object)
		for _, k := range []string{"dependencies", "peerDependencies"} {
			list, _ := entry[k].(object)
			if want, named := list[up.Package]; named {
				if fits := Satisfies(up.To, want); fits != FitYes {
					rows = append(rows, row{Conflict{installedName(path), want, fits.pointer()}, path})
				}
			}
		}
	}
	slices.SortStableFunc(rows, func(a, b row) int { return cmp.Or(wire.Compare(a.By, b.By), wire.Compare(a.path, b.path)) })
	out := make([]Conflict, len(rows))
	for i, r := range rows {
		out[i] = r.Conflict
	}
	return out
}

// installedName is the package of a place such as node_modules/a/node_modules/b.
func installedName(path string) string {
	if at := strings.LastIndex(path, "node_modules/"); at >= 0 {
		return path[at+len("node_modules/"):]
	}
	return path
}
