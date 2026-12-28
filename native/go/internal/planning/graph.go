package planning

import (
	"cmp"
	"slices"
	"strconv"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// node is one item of a dependency graph.
type node[K comparable] struct {
	id   K
	deps []K
}

func smallNumber(s string) (int64, bool) {
	if s == "" || len(s) > 15 {
		return 0, false
	}
	for i := 0; i < len(s); i++ {
		if !digit(s[i]) {
			return 0, false
		}
	}
	n, _ := strconv.ParseInt(s, 10, 64)
	return n, true
}

// byID sorts issue numbers as numbers and all other names by code unit.
func byID(a, b string) int {
	x, first := smallNumber(a)
	y, second := smallNumber(b)
	if first && second {
		return cmp.Compare(x, y)
	}
	return wire.Compare(a, b)
}

func byIssue(a, b int) int { return cmp.Compare(a, b) }

// cycles are the groups of nodes that depend on each other, and nodes that depend on themselves. It is Tarjan's algorithm
// without recursion, so a long chain cannot use up the stack.
func cycles[K comparable](nodes []node[K], order func(a, b K) int) [][]K {
	type state struct {
		deps     []K
		num, low int
		seen, on bool
	}
	all, ids := make(map[K]*state, len(nodes)), make([]K, 0, len(nodes))
	for _, n := range nodes {
		if all[n.id] == nil {
			ids = append(ids, n.id)
		}
		d := slices.Clone(n.deps)
		slices.SortStableFunc(d, order)
		all[n.id] = &state{deps: d}
	}
	slices.SortStableFunc(ids, order)
	type step struct {
		id   K
		s    *state
		next int
	}
	var stack []K
	count, out := 0, [][]K{}
	for _, root := range ids {
		if all[root].seen {
			continue
		}
		work := []step{{id: root, s: all[root]}}
		for len(work) > 0 {
			top := &work[len(work)-1]
			s := top.s
			if top.next == 0 {
				s.num, s.low, s.seen, s.on = count, count, true, true
				count++
				stack = append(stack, top.id)
			}
			if top.next < len(s.deps) {
				d := s.deps[top.next]
				top.next++
				if to := all[d]; to != nil && !to.seen {
					work = append(work, step{id: d, s: to})
				} else if to != nil && to.on {
					s.low = min(s.low, to.num)
				}
				continue
			}
			id := top.id
			work = work[:len(work)-1]
			if len(work) > 0 {
				p := work[len(work)-1].s
				p.low = min(p.low, s.low)
			}
			if s.low != s.num {
				continue
			}
			var group []K
			for {
				w := stack[len(stack)-1]
				stack = stack[:len(stack)-1]
				all[w].on = false
				group = append(group, w)
				if w == id {
					break
				}
			}
			if len(group) > 1 || slices.Contains(s.deps, id) {
				slices.SortStableFunc(group, order)
				out = append(out, group)
			}
		}
	}
	slices.SortStableFunc(out, func(a, b []K) int { return order(a[0], b[0]) })
	return out
}

// topological is one fixed order in which every node follows its dependencies. Nodes in or behind a cycle are returned apart.
func topological[K comparable](nodes []node[K], order func(a, b K) int) (sorted, stuck []K) {
	left, users := make(map[K]int, len(nodes)), make(map[K][]K, len(nodes))
	for _, n := range nodes {
		left[n.id] = 0
	}
	for _, n := range nodes {
		seen := map[K]bool{}
		for _, d := range n.deps {
			if _, ok := left[d]; ok && !seen[d] {
				seen[d] = true
				left[n.id]++
				users[d] = append(users[d], n.id)
			}
		}
	}
	var ready []K
	for _, n := range nodes {
		if left[n.id] == 0 {
			ready = append(ready, n.id)
		}
	}
	slices.SortStableFunc(ready, order)
	sorted, stuck = []K{}, []K{}
	for len(ready) > 0 {
		var next []K
		for _, id := range ready {
			sorted = append(sorted, id)
			for _, u := range users[id] {
				if left[u]--; left[u] == 0 {
					next = append(next, u)
				}
			}
		}
		slices.SortStableFunc(next, order)
		ready = next
	}
	for _, n := range nodes {
		if left[n.id] > 0 {
			stuck = append(stuck, n.id)
		}
	}
	slices.SortStableFunc(stuck, order)
	return sorted, stuck
}
