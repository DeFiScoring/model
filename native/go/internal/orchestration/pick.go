package orchestration

import (
	"cmp"
	"maps"
	"slices"
)

// entry is a waiting task with what it went through.
type entry struct {
	Waiting
	plan     Plan
	priority int64
	passed   int64 // how many later choices of its owner went to another task
	blocked  int64 // how many tasks started while something that it needs was in use
}

// need is what a held task uses, or what is kept free for a reserved one.
type need struct {
	task        Task
	worktree    string
	reserved    bool
	tokens      int64 // only for a reserved task
	profileSlot bool  // holds a place under a profile cap while the task waits
}

// line chooses the next task.
//
// Owners take turns. An owner that joins goes to the end of the ring, so between two turns of one owner every other owner has at
// most one turn. Inside one owner the higher priority goes first, but a task that was passed over `patience` times goes before all
// that were not, the oldest first. So a task that nothing blocks starts after at most (patience + older tasks of its owner + 1) *
// owners starts.
//
// A task whose worktree, files, tokens or slot are in use is skipped, so the others go on. After `patience` starts of others it is
// reserved: nothing may start that uses its files, worktree, reserved profile slot, or tokens that it lacks. It starts when
// the tasks that already run end and its owner has a turn. Any free global slot can serve that turn.
type line struct {
	patience int64
	limits   Limits
	starts   int64
	turn     map[string]int64 // owner → the start at which it had its last turn or joined
	waits    map[string]*entry
}

func newLine(patience int64, limits Limits) *line {
	return &line{patience: patience, limits: limits, turn: map[string]int64{}, waits: map[string]*entry{}}
}

// refresh takes over what the store says now. A task that stays keeps its counts.
func (l *line) refresh(now []*entry) {
	next, owners := map[string]*entry{}, map[string]bool{}
	for _, e := range now {
		if old := l.waits[e.Task.ID]; old != nil {
			e.passed, e.blocked = old.passed, old.blocked
		}
		next[e.Task.ID] = e
		owners[e.Owner] = true
	}
	l.waits = next
	maps.DeleteFunc(l.turn, func(o string, _ int64) bool { return !owners[o] })
	for o := range owners {
		if _, there := l.turn[o]; !there {
			l.turn[o] = l.starts
		}
	}
}

// possible is false for a task that can never start under these limits.
func (l *line) possible(t Task) bool {
	limit, bounded := l.limits.MaxProfile[t.Profile]
	return t.Budget.MaxTokens <= l.limits.MaxTokens && (!bounded || limit > 0)
}

// fits tells whether a task can run beside the held ones.
func (l *line) fits(e *entry, held []need) bool {
	tokens, profile := e.Task.Budget.MaxTokens, int64(0)
	slots := int64(0)
	for _, h := range held {
		if h.reserved {
			tokens += h.tokens
			if h.profileSlot && h.task.Profile == e.Task.Profile {
				profile++
			}
		} else {
			slots++
			tokens += h.task.Budget.MaxTokens
			if h.task.Profile == e.Task.Profile {
				profile++
			}
		}
		if e.Task.Mode == Write && h.task.Mode == Write && (h.worktree == e.plan.Worktree || sameScope(h.task, e.Task)) {
			return false
		}
	}
	limit, bounded := l.limits.MaxProfile[e.Task.Profile]
	return slots < l.limits.MaxRunning && tokens <= l.limits.MaxTokens && (!bounded || profile < limit)
}

// next chooses a task, or nil when none can start. The caller starts it: the choice counts as a start.
func (l *line) next(held []need) *entry {
	all := slices.SortedFunc(maps.Values(l.waits), func(a, b *entry) int { return cmp.Compare(a.Order, b.Order) })
	used := int64(0)
	for _, h := range held {
		used += h.task.Budget.MaxTokens
	}
	// The older reservation goes first, so two of them cannot stop each other. One that is in the way of an older one has none yet.
	reserved := []need{}
	free := map[*entry]bool{}
	for _, e := range all {
		if e.blocked < l.patience || !l.fits(e, reserved) {
			continue
		}
		free[e] = l.fits(e, append(slices.Clone(held), reserved...))
		_, bounded := l.limits.MaxProfile[e.Task.Profile]
		r := need{task: e.Task, worktree: e.plan.Worktree, reserved: true, profileSlot: bounded}
		if used+e.Task.Budget.MaxTokens > l.limits.MaxTokens {
			r.tokens = e.Task.Budget.MaxTokens
		}
		reserved = append(reserved, r)
	}
	whole := append(slices.Clone(held), reserved...)
	for _, e := range all {
		if _, done := free[e]; !done {
			free[e] = l.fits(e, whole)
		}
	}
	slices.SortStableFunc(all, func(a, b *entry) int {
		late := func(e *entry) int64 {
			if e.passed >= l.patience {
				return 0
			}
			return 1
		}
		first := cmp.Or(cmp.Compare(l.turn[a.Owner], l.turn[b.Owner]), cmp.Compare(a.Owner, b.Owner), cmp.Compare(late(a), late(b)))
		if first == 0 && late(a) == 1 {
			first = cmp.Compare(b.priority, a.priority)
		}
		return first // and then the oldest, because the sort is stable
	})
	i := slices.IndexFunc(all, func(e *entry) bool { return free[e] })
	if i < 0 {
		return nil
	}
	won := all[i]
	l.starts++
	l.turn[won.Owner] = l.starts
	delete(l.waits, won.Task.ID)
	for _, e := range l.waits {
		if !free[e] {
			e.blocked++
		}
		if e.Owner == won.Owner {
			e.passed++
		}
	}
	return won
}
