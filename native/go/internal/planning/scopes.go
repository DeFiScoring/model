package planning

import (
	"slices"
	"strings"
)

// scopeIndex finds overlapping paths without comparing every pair. It proposes candidates, and the caller still checks each one.
type scopeIndex struct {
	exact map[string][]int // owners of a path at a place
	below map[string][]int // owners of a path at that place or anywhere under it
}

type scopeEntry struct {
	owner int
	path  string
}

// places calls f for the root and for every directory down to the path itself. All spellings of one path give the same places.
func places(path string, f func(place string)) (last string) {
	f("")
	clean := strings.HasPrefix(path, "/") || strings.HasSuffix(path, "/") || strings.Contains(path, "//")
	if clean {
		path = strings.Join(strings.FieldsFunc(path, func(r rune) bool { return r == '/' }), "/")
	}
	if path == "" {
		return ""
	}
	for i := 0; i < len(path); i++ {
		if path[i] == '/' {
			f(path[:i])
		}
	}
	f(path)
	return path
}

func newScopeIndex(entries []scopeEntry) *scopeIndex {
	x := &scopeIndex{map[string][]int{}, map[string][]int{}}
	add := func(m map[string][]int, k string, owner int) {
		if l := m[k]; len(l) == 0 || l[len(l)-1] != owner {
			m[k] = append(l, owner)
		}
	}
	for _, e := range entries {
		add(x.exact, places(e.path, func(p string) { add(x.below, p, e.owner) }), e.owner)
	}
	return x
}

// near calls f for owners with a path that covers this one, or that this one covers. An owner can come more than once.
func (x *scopeIndex) near(path string, f func(owner int)) {
	last := places(path, func(p string) {
		for _, o := range x.exact[p] {
			f(o)
		}
	})
	for _, o := range x.below[last] {
		f(o)
	}
}

// inside are the owners with a path at this place or under it.
func (x *scopeIndex) inside(path string) []int {
	return x.below[places(path, func(string) {})]
}

// overlappingPairs are the pairs i < j whose paths can overlap, in the order of two nested loops.
func overlappingPairs(lists [][]string) [][2]int {
	var entries []scopeEntry
	for i, l := range lists {
		for _, p := range l {
			entries = append(entries, scopeEntry{i, p})
		}
	}
	index, out := newScopeIndex(entries), [][2]int{}
	seen := make([]int, len(lists)) // i+1 when j was already found for i
	for i, l := range lists {
		var near []int
		for _, p := range l {
			index.near(p, func(j int) {
				if j > i && seen[j] != i+1 {
					seen[j] = i + 1
					near = append(near, j)
				}
			})
		}
		slices.Sort(near)
		for _, j := range near {
			out = append(out, [2]int{i, j})
		}
	}
	return out
}
