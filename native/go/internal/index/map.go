package index

import (
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// MapOptions says how files form areas. With ByOwner, an area is the issue that owns the files. Otherwise it is a directory
// with at most Depth names. Owners can be nil. Examples is the number of edges shown for each dependency.
type MapOptions struct {
	Depth    int
	ByOwner  bool
	Owners   *wire.Ownership
	Examples int
}

// DefaultMap groups by two levels of directories.
var DefaultMap = MapOptions{Depth: 2, Examples: 3}

// EntryPoint is where the outside starts the code of an area: a "route", a "command" of a manifest or a "job" of a workflow.
// Name is the route, or the file that starts it.
type EntryPoint struct {
	Kind   string `json:"kind"`
	Name   string `json:"name"`
	Path   string `json:"path"`
	Symbol string `json:"symbol,omitzero"`
}

// TableName is a table with the directory of its migrations.
type TableName struct {
	Schema string `json:"schema"`
	Table  string `json:"table"`
}

// Example is one edge behind a dependency.
type Example struct {
	Confidence float64 `json:"confidence"`
	From       string  `json:"from"`
	To         string  `json:"to"`
	Type       string  `json:"type"`
}

// Dependency counts the edges from one area to another. Code tells whether one of them is an import, a call or a use.
type Dependency struct {
	Area          string         `json:"area"`
	Code          bool           `json:"code"`
	Edges         int            `json:"edges"`
	Examples      []Example      `json:"examples"`
	MinConfidence float64        `json:"min_confidence"`
	Types         map[string]int `json:"types"`
}

// AreaGaps is what the index could not see in an area. Each of these can hide a dependency.
type AreaGaps struct {
	Excluded              map[string]int `json:"excluded"`
	FilesWithErrors       int            `json:"files_with_errors"`
	Unresolved            map[string]int `json:"unresolved"`
	UnresolvedMemberCalls int            `json:"unresolved_member_calls"`
}

func (g AreaGaps) none() bool {
	return len(g.Excluded) == 0 && len(g.Unresolved) == 0 && g.FilesWithErrors == 0 && g.UnresolvedMemberCalls == 0
}

// Area is one group of files. DependenciesComplete is false when a gap can hide a dependency, so an empty list proves nothing.
type Area struct {
	Defines              []TableName    `json:"defines"`
	Dependencies         []Dependency   `json:"dependencies"`
	DependenciesComplete bool           `json:"dependencies_complete"`
	EntryPoints          []EntryPoint   `json:"entry_points"`
	Exported             int            `json:"exported_symbols"`
	Files                int            `json:"files"`
	Gaps                 AreaGaps       `json:"gaps"`
	Name                 string         `json:"name"`
	Owners               []int          `json:"owners"`
	Reads                []TableName    `json:"reads"`
	Roles                map[string]int `json:"roles"`
	Symbols              int            `json:"symbols"`
	TestedFiles          int            `json:"tested_files"`
	Unowned              int            `json:"unowned_files"`
	Writes               []TableName    `json:"writes"`
}

// Cycle is a set of areas or files in which each one reaches every other. Example is a shortest way round from the first member.
type Cycle struct {
	Example []string `json:"example"`
	Members []string `json:"members"`
}

// ArchitectureMap is dsi.architecture-map.v1. Gaps names what holds for the whole map. A file with a "tested-by" edge counts as tested.
type ArchitectureMap struct {
	AlteredPaths int      `json:"altered_paths"`
	AreaCycles   []Cycle  `json:"area_cycles"`
	Areas        []Area   `json:"areas"`
	Commit       string   `json:"commit"`
	Digest       string   `json:"digest,omitzero"`
	FileCycles   []Cycle  `json:"file_cycles"`
	Gaps         []string `json:"gaps"`
	GroupedBy    string   `json:"grouped_by"`
	Repo         string   `json:"repo"`
	Schema       string   `json:"schema"`
	WithoutTests []string `json:"without_tests"`

	areaOf func(string) string
}

const unowned = "unowned"

func (o MapOptions) grouping() (label string, areaOf func(string) string, err error) {
	if o.ByOwner {
		if o.Owners == nil {
			return "", nil, wire.Fail(wire.Usage, "ownership_missing")
		}
		return "owner", func(p string) string {
			if n := o.Owners.OwnerOf(p); n > 0 {
				return "#" + strconv.Itoa(n)
			}
			return unowned
		}, nil
	}
	if o.Depth < 1 || o.Depth > 32 {
		return "", nil, wire.Fail(wire.Usage, "bad_depth")
	}
	return "directory:" + strconv.Itoa(o.Depth), func(p string) string {
		names := strings.Split(p, "/")
		if len(names) == 1 {
			return "."
		}
		return strings.Join(names[:min(o.Depth, len(names)-1)], "/")
	}, nil
}

// shownPaths cleans the paths of an answer in the way of GitHub text, because an answer can reach a public place.
// Two paths never look the same.
type shownPaths struct {
	seen    map[string]string
	used    map[string]bool
	altered int
}

func (s *shownPaths) path(p string) string {
	if v, ok := s.seen[p]; ok {
		return v
	}
	v, _ := githubsnapshot.CleanPath(p)
	v = strings.Map(func(r rune) rune {
		if unicode.IsControl(r) { // CleanPath keeps line breaks and tabs
			return '\ufffd'
		}
		return r
	}, v)
	altered := v != p
	if altered {
		s.altered++
	}
	if s.seen == nil {
		s.seen, s.used = map[string]string{}, map[string]bool{}
	}
	for plain, n := v, 2; s.used[v]; n++ {
		v = plain + "~" + strconv.Itoa(n)
	}
	s.seen[p], s.used[v] = v, true
	return v
}

func (s *shownPaths) node(n Node) string {
	if n.Symbol == nil {
		return s.path(n.Path)
	}
	return s.path(n.Path) + "#" + githubsnapshot.Line(*n.Symbol, 200)
}

func isCode(kind string) bool { return kind == "imports" || kind == "calls" || kind == "uses" }

// Map groups the files of an index into areas and says how the areas depend on each other. It reads nothing but the index.
func Map(x *Index, o MapOptions) (*ArchitectureMap, error) {
	label, areaOf, err := o.grouping()
	if err != nil {
		return nil, err
	}
	if o.Examples < 0 {
		return nil, wire.Fail(wire.Usage, "bad_limit")
	}
	m := &ArchitectureMap{Schema: "dsi.architecture-map.v1", Repo: x.Repo, Commit: x.Commit, GroupedBy: label, Gaps: []string{}, WithoutTests: []string{}, areaOf: areaOf}
	var shown shownPaths
	areas, owners := map[string]*Area{}, map[string]map[int]bool{}
	area := func(path string) *Area {
		k := areaOf(path)
		if areas[k] == nil {
			areas[k] = &Area{
				Name: shown.path(k), Roles: map[string]int{}, EntryPoints: []EntryPoint{}, Reads: []TableName{}, Writes: []TableName{}, Defines: []TableName{},
				Dependencies: []Dependency{}, Gaps: AreaGaps{Excluded: map[string]int{}, Unresolved: map[string]int{}},
			}
			owners[k] = map[int]bool{}
		}
		return areas[k]
	}
	sources, unownedFiles := map[string]int{}, 0
	for _, p := range sortedKeys(x.Files) {
		a, f := area(p), x.Files[p]
		a.Files++
		role := string(f.Role)
		if role == "" {
			role = "none"
		}
		a.Roles[role]++
		if role == "source" {
			sources[areaOf(p)]++
		}
		if len(f.Errors) > 0 {
			a.Gaps.FilesWithErrors++
		}
		a.Gaps.UnresolvedMemberCalls += f.UnresolvedMemberCalls
		if o.Owners != nil {
			if n := o.Owners.OwnerOf(p); n > 0 {
				owners[areaOf(p)][n] = true
			} else {
				a.Unowned++
				unownedFiles++
			}
		}
	}
	for _, e := range x.Excluded {
		area(e.Path).Gaps.Excluded[e.Reason]++
	}
	for _, s := range x.Symbols {
		a := area(s.Path)
		a.Symbols++
		if s.Exported {
			a.Exported++
		}
	}
	for _, g := range x.Unresolved {
		if g.From.Path != "" {
			area(g.From.Path).Gaps.Unresolved[g.Type+":"+g.Reason]++
		}
	}
	m.edges(x, area, areas, &shown, o.Examples)
	m.FileCycles = fileCycles(x, &shown)

	for _, k := range sortedKeys(areas) {
		a := areas[k]
		a.DependenciesComplete = a.Gaps.none()
		if o.Owners != nil {
			a.Owners = []int{}
			for n := range owners[k] {
				a.Owners = append(a.Owners, n)
			}
			slices.Sort(a.Owners)
		}
		if sources[k] > 0 && a.TestedFiles == 0 {
			m.WithoutTests = append(m.WithoutTests, a.Name)
		}
		m.Areas = append(m.Areas, *a)
	}
	if m.Areas == nil {
		m.Areas = []Area{}
		m.Gaps = append(m.Gaps, "no_files")
	}
	if o.Owners == nil {
		m.Gaps = append(m.Gaps, "no_ownership_file")
	} else if unownedFiles > 0 {
		m.Gaps = append(m.Gaps, "files_without_owner")
	}
	if len(x.Unresolved) > 0 {
		m.Gaps = append(m.Gaps, "unresolved_references")
	}
	if len(x.Excluded) > 0 {
		m.Gaps = append(m.Gaps, "excluded_files")
	}
	m.AlteredPaths = shown.altered
	if m.AlteredPaths > 0 {
		m.Gaps = append(m.Gaps, "altered_paths")
	}
	m.Digest, err = wire.Digest(m)
	return m, err
}

// edges adds the entry points, the tables, the tests and the dependencies.
func (m *ArchitectureMap) edges(x *Index, area func(string) *Area, areas map[string]*Area, shown *shownPaths, examples int) {
	served := map[string][]*Edge{}
	for i := range x.Edges {
		if e := &x.Edges[i]; e.Type == "implements-route" {
			served[e.To.Key()] = append(served[e.To.Key()], e)
		}
	}
	type link struct{ from, to string }
	found, graph := map[link]*Dependency{}, map[string][]string{}
	depend := func(from, to Node, kind string, confidence float64) {
		l := link{m.areaOf(from.Path), m.areaOf(to.Path)}
		if l.from == l.to {
			return
		}
		d := found[l]
		if d == nil {
			d = &Dependency{Area: shown.path(l.to), MinConfidence: confidence, Types: map[string]int{}, Examples: []Example{}}
			found[l] = d
		}
		if isCode(kind) && !d.Code {
			d.Code = true
			graph[l.from] = append(graph[l.from], l.to)
		}
		d.Edges++
		d.Types[kind]++
		d.MinConfidence = min(d.MinConfidence, confidence)
		// The surest examples, in the order of the index.
		at := slices.IndexFunc(d.Examples, func(e Example) bool { return e.Confidence < confidence })
		if at < 0 {
			at = len(d.Examples)
		}
		if at < examples {
			d.Examples = slices.Insert(d.Examples, at, Example{confidence, shown.node(from), shown.node(to), kind})
			d.Examples = d.Examples[:min(len(d.Examples), examples)]
		}
	}
	addTable := func(list *[]TableName, n Node) {
		if t := (TableName{shown.path(n.Schema), githubsnapshot.Line(n.Table, 200)}); !slices.Contains(*list, t) {
			*list = append(*list, t)
		}
	}
	entries, tested := map[EntryPoint]bool{}, map[string]bool{}
	enter := func(p EntryPoint, path string) {
		if !entries[p] {
			entries[p] = true
			area(path).EntryPoints = append(area(path).EntryPoints, p)
		}
	}
	for i := range x.Edges {
		e := &x.Edges[i]
		switch e.Type {
		case "reads-table":
			addTable(&area(e.From.Path).Reads, e.To)
		case "writes-table":
			addTable(&area(e.From.Path).Writes, e.To)
		case "migrates":
			addTable(&area(e.From.Path).Defines, e.To)
		case "implements-route":
			name := e.To.Route.Path
			if e.To.Route.Method != nil {
				name = *e.To.Route.Method + " " + name
			}
			enter(EntryPoint{"route", githubsnapshot.Line(name, 200), shown.path(e.From.Path), githubsnapshot.Line(Text(e.From.Symbol), 200)}, e.From.Path)
		case "references-route":
			for _, s := range served[e.To.Key()] {
				depend(e.From, s.From, e.Type, min(e.Confidence, s.Confidence))
			}
		case "tested-by":
			// This is the edge of a test in reverse. The test's own edge is the dependency.
			if !tested[e.From.Path] && x.Files[e.From.Path].Role == "source" {
				tested[e.From.Path] = true
				area(e.From.Path).TestedFiles++
			}
		default:
			if e.From.Path == "" || e.To.Path == "" {
				continue
			}
			kind := map[OrNull]string{"manifest": "command", "workflow": "job"}[x.Files[e.From.Path].Language]
			if e.Type == "runs" && kind != "" {
				enter(EntryPoint{Kind: kind, Name: shown.path(e.From.Path), Path: shown.path(e.To.Path)}, e.To.Path)
			}
			depend(e.From, e.To, e.Type, e.Confidence)
		}
	}
	links := slices.SortedFunc(maps.Keys(found), func(a, b link) int {
		if c := wire.Compare(a.from, b.from); c != 0 {
			return c
		}
		return wire.Compare(a.to, b.to)
	})
	for _, l := range links {
		a := areas[l.from]
		a.Dependencies = append(a.Dependencies, *found[l])
	}
	m.AreaCycles = cyclesOf(graph, shown)
}

func fileCycles(x *Index, shown *shownPaths) []Cycle {
	graph, seen := map[string][]string{}, map[[2]string]bool{}
	for i := range x.Edges {
		e := &x.Edges[i]
		k := [2]string{e.From.Path, e.To.Path}
		if isCode(e.Type) && k[0] != "" && k[1] != "" && k[0] != k[1] && !seen[k] {
			seen[k] = true
			graph[k[0]] = append(graph[k[0]], k[1])
		}
	}
	return cyclesOf(graph, shown)
}

// cyclesOf finds the strongly connected components with more than one member (Tarjan). The largest comes first.
func cyclesOf(graph map[string][]string, shown *shownPaths) []Cycle {
	for _, to := range graph {
		slices.SortFunc(to, wire.Compare)
	}
	index, low, open := map[string]int{}, map[string]int{}, map[string]bool{}
	var stack []string
	var groups [][]string
	var visit func(string)
	visit = func(v string) {
		index[v] = len(index) + 1
		low[v] = index[v]
		stack = append(stack, v)
		open[v] = true
		for _, w := range graph[v] {
			if index[w] == 0 {
				visit(w)
				low[v] = min(low[v], low[w])
			} else if open[w] {
				low[v] = min(low[v], index[w])
			}
		}
		if low[v] != index[v] {
			return
		}
		at := len(stack) - 1
		for stack[at] != v {
			at--
		}
		group := slices.Clone(stack[at:])
		stack = stack[:at]
		for _, w := range group {
			open[w] = false
		}
		if len(group) > 1 {
			slices.SortFunc(group, wire.Compare)
			groups = append(groups, group)
		}
	}
	for _, v := range sortedKeys(graph) {
		if index[v] == 0 {
			visit(v)
		}
	}
	slices.SortFunc(groups, func(a, b []string) int {
		if len(a) != len(b) {
			return len(b) - len(a)
		}
		return wire.Compare(a[0], b[0])
	})
	out := []Cycle{}
	for _, g := range groups {
		c := Cycle{Members: []string{}, Example: []string{}}
		for _, v := range g {
			c.Members = append(c.Members, shown.path(v))
		}
		for _, v := range wayRound(graph, g) {
			c.Example = append(c.Example, shown.path(v))
		}
		out = append(out, c)
	}
	return out
}

// wayRound is a shortest way from the first member back to itself.
func wayRound(graph map[string][]string, group []string) []string {
	inside, before := map[string]bool{}, map[string]string{}
	for _, v := range group {
		inside[v] = true
	}
	start := group[0]
	for queue := []string{start}; len(queue) > 0; queue = queue[1:] {
		v := queue[0]
		for _, w := range graph[v] {
			if w == start {
				way := []string{start}
				for ; v != start; v = before[v] {
					way = append(way, v)
				}
				way = append(way, start)
				slices.Reverse(way)
				return way
			}
			if _, seen := before[w]; inside[w] && !seen {
				before[w] = v
				queue = append(queue, w)
			}
		}
	}
	return nil
}

// mermaidText keeps only harmless signs. Mermaid shows "#NUMBER;" as the character, so a name cannot end a label or add a statement.
func mermaidText(s string) string {
	var b strings.Builder
	for _, r := range s {
		if r < 0x80 && (r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || strings.ContainsRune(" /._-,()", r)) {
			b.WriteRune(r)
		} else {
			fmt.Fprintf(&b, "#%d;", r)
		}
	}
	return b.String()
}

const (
	// DefaultMermaid is the usual size of a diagram, below the limit of 50,000 characters of common viewers.
	DefaultMermaid = 20_000
	mermaidRoom    = 400 // for the lines that say what is missing
	mermaidEdges   = 400 // viewers refuse a diagram with more than 500 edges
)

// Mermaid draws the areas and their dependencies in at most limit bytes. The dependencies with the most edges come first. A
// dotted line has no code edge or an edge with a confidence below 0.5. The last box says what was left out and what is unknown.
func (m *ArchitectureMap) Mermaid(limit int) (string, error) {
	if limit < 1000 {
		return "", wire.Fail(wire.Usage, "bad_limit")
	}
	type drawn struct {
		from int
		d    *Dependency
	}
	place, all, incomplete := map[string]int{}, []drawn{}, 0
	for i := range m.Areas {
		place[m.Areas[i].Name] = i
		if !m.Areas[i].DependenciesComplete {
			incomplete++
		}
		for k := range m.Areas[i].Dependencies {
			all = append(all, drawn{i, &m.Areas[i].Dependencies[k]})
		}
	}
	slices.SortStableFunc(all, func(a, b drawn) int { return b.d.Edges - a.d.Edges })
	var b strings.Builder
	b.WriteString("%% dsi.architecture-map.v1 " + m.Commit + "\nflowchart LR\n")
	shown := map[int]bool{}
	node := func(i int) string {
		if shown[i] {
			return ""
		}
		a := &m.Areas[i]
		s := fmt.Sprintf("  a%d[\"%s<br/>%d files, %d symbols", i, mermaidText(a.Name), a.Files, a.Symbols)
		if !a.DependenciesComplete {
			s += "<br/>dependencies incomplete"
		}
		return s + "\"]\n"
	}
	edges := 0
	for _, x := range all {
		to := place[x.d.Area]
		arrow := "-->"
		if !x.d.Code || x.d.MinConfidence < 0.5 {
			arrow = "-.->"
		}
		text := node(x.from) + node(to) + fmt.Sprintf("  a%d %s|%d| a%d\n", x.from, arrow, x.d.Edges, to)
		if edges == mermaidEdges || b.Len()+len(text) > limit-mermaidRoom {
			break
		}
		b.WriteString(text)
		shown[x.from], shown[to] = true, true
		edges++
	}
	for i := range m.Areas {
		if s := node(i); b.Len()+len(s) <= limit-mermaidRoom && s != "" {
			b.WriteString(s)
			shown[i] = true
		}
	}
	fmt.Fprintf(&b, "  note[\"Left out: %d of %d areas, %d of %d dependencies.<br/>In %d areas a gap can hide a dependency.<br/>%d area cycles, %d file cycles.\"]\n",
		len(m.Areas)-len(shown), len(m.Areas), len(all)-edges, len(all), incomplete, len(m.AreaCycles), len(m.FileCycles))
	return b.String(), nil
}
