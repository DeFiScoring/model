package gitread

import (
	"bytes"
	"context"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// State tells whether the changes of a commit were read.
type State string

// Only the changes of a Read commit are known. A commit is at the Boundary when this clone has other parents for it than
// the commit names, as in a shallow clone. Git would then show the whole tree as added.
const (
	Read      State = "read"
	OverLimit State = "over_limit"
	TooOld    State = "too_old"
	Boundary  State = "boundary"
)

// Touch is one path that a commit changed. Status is A, M, D, T or R. From is the old name of a certain rename, and only then set.
type Touch struct {
	Status string
	Path   string
	From   string
}

// Commit is one commit of a history. Time is the committer time in seconds. Subject is untrusted text: names and addresses that
// this package recognizes are gone, and the caller must still clean it. A merge lists only the paths that differ from every parent.
type Commit struct {
	ID      string
	Parents []string
	Time    int64
	State   State
	Subject string
	Touched []Touch
}

// HistoryOptions bounds a history: at most MaxCommits commits, and none that is older than Since (seconds, 0 is no bound).
// Workers is the number of Git processes. It never changes the result.
type HistoryOptions struct {
	MaxCommits int
	Since      int64
	Workers    int
}

// MaxHistory is the highest limit of a history.
const MaxHistory = 100_000

const historyBatch = 200

// History lists every reachable commit, newest first and children before parents. The commits outside the bounds are listed
// too, without their changes, so the caller can say what is missing.
func (r Repo) History(ctx context.Context, commit string, o HistoryOptions) ([]Commit, error) {
	if !hex40.MatchString(commit) {
		return nil, wire.Fail(wire.Usage, "bad_object_id")
	}
	if o.MaxCommits < 1 || o.MaxCommits > MaxHistory || o.Since < 0 {
		return nil, wire.Fail(wire.Usage, "bad_history_limit")
	}
	out, _, err := r.Read(ctx, nil, nil, "rev-list", "--date-order", "--timestamp", "--parents", commit)
	if err != nil {
		return nil, err
	}
	all, read := []Commit{}, []int{}
	for line := range strings.Lines(string(out)) {
		f := strings.Fields(line)
		if len(f) < 2 {
			return nil, malformed()
		}
		at, err := strconv.ParseInt(f[0], 10, 64)
		if err != nil {
			return nil, malformed()
		}
		c := Commit{ID: f[1], Parents: f[2:], Time: at, State: Read}
		if at < o.Since {
			c.State = TooOld
		} else if len(read) == o.MaxCommits {
			c.State = OverLimit
		} else {
			read = append(read, len(all))
		}
		all = append(all, c)
	}
	workers := o.Workers
	if workers < 1 {
		workers = min(4, runtime.GOMAXPROCS(0))
	}
	batches := slices.Collect(slices.Chunk(read, historyBatch))
	people, errs := make([][][]string, len(batches)), make([]error, len(batches))
	next := make(chan int)
	var wg sync.WaitGroup
	for range min(workers, len(batches)) {
		wg.Go(func() {
			for i := range next {
				people[i], errs[i] = r.readCommits(ctx, all, batches[i])
			}
		})
	}
	for i := range batches {
		next <- i
	}
	close(next)
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			return nil, err
		}
	}
	hideNames(all, read, slices.Concat(people...))
	return all, nil
}

func malformed() error { return wire.Fail(wire.Failed, "git_answer_malformed") }

// readCommits fills one batch and returns the names of the people of each commit. Only hideNames sees them.
func (r Repo) readCommits(ctx context.Context, all []Commit, batch []int) ([][]string, error) {
	var ids strings.Builder
	for _, i := range batch {
		ids.WriteString(all[i].ID + "\n")
	}
	out, _, err := r.Read(ctx, []byte(ids.String()), nil, "cat-file", "--batch")
	if err != nil {
		return nil, err
	}
	people := make([][]string, len(batch))
	place := map[string]int{}
	ids.Reset()
	for k, i := range batch {
		head, rest, _ := bytes.Cut(out, []byte{'\n'})
		f := strings.Fields(string(head))
		if len(f) != 3 || f[0] != all[i].ID || f[1] != "commit" {
			return nil, malformed()
		}
		n, err := strconv.Atoi(f[2])
		if err != nil || n < 0 || n+1 > len(rest) {
			return nil, malformed()
		}
		var parents []string
		parents, people[k], all[i].Subject = parseCommit(string(rest[:n]))
		out = rest[n+1:]
		if !slices.Equal(parents, all[i].Parents) {
			all[i].State = Boundary
			continue
		}
		place[all[i].ID] = i
		ids.WriteString(all[i].ID + "\n")
	}
	if len(place) == 0 {
		return people, nil
	}
	// At 100% Git pairs files by their object IDs only, so it compares no content and guesses nothing.
	out, _, err = r.Read(ctx, []byte(ids.String()), nil, "diff-tree", "--stdin", "-r", "-z", "--root", "--raw", "--no-abbrev", "-M100%", "-c")
	if err != nil {
		return nil, err
	}
	return people, readTouched(all, place, strings.Split(string(out), "\x00"))
}

// change is one raw line of a comparison.
type change struct {
	Touch
	old, new string
}

func readTouched(all []Commit, place map[string]int, f []string) error {
	at, list := -1, []change{}
	flush := func() {
		if at >= 0 {
			all[at].Touched = certain(list)
		}
		list = list[:0]
	}
	for i := 0; i < len(f); i++ {
		if !strings.HasPrefix(f[i], ":") {
			if f[i] == "" && i == len(f)-1 {
				break
			}
			k, ok := place[f[i]]
			if !ok {
				return malformed()
			}
			flush()
			at = k
			continue
		}
		// ":MODE MODE ID ID STATUS", and one more colon, mode and ID for each further parent.
		parents := len(f[i]) - len(strings.TrimLeft(f[i], ":"))
		h := strings.Fields(f[i][parents:])
		if at < 0 || len(h) != 2*parents+3 || i+1 >= len(f) {
			return malformed()
		}
		c := change{old: h[parents+1], new: h[2*parents+1]}
		c.Status = h[2*parents+2][:1]
		if parents > 1 {
			c.Status = "M"
			if strings.Trim(c.new, "0") == "" {
				c.Status = "D"
			}
		}
		i++
		c.Path = validPath(f[i])
		if parents == 1 && c.Status == "R" {
			if i++; i >= len(f) {
				return malformed()
			}
			c.From, c.Path = c.Path, validPath(f[i])
		}
		list = append(list, c)
	}
	flush()
	return nil
}

// validPath marks a path that is not UTF-8. The index never holds such a path.
func validPath(p string) string { return strings.ToValidUTF8(p, "\ufffd") }

const emptyBlob = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"

// certain keeps a rename only when no other file of the commit has the same content. Git picks one of several equal files by
// their names, and that is a guess. An uncertain rename becomes a delete and an add.
func certain(list []change) []Touch {
	gone, come := map[string]int{}, map[string]int{}
	for _, c := range list {
		if c.Status == "R" || c.Status == "D" {
			gone[c.old]++
		}
		if c.Status == "R" || c.Status == "A" {
			come[c.new]++
		}
	}
	out := make([]Touch, 0, len(list))
	for _, c := range list {
		if c.Status == "R" && (c.old != c.new || c.old == emptyBlob || gone[c.old] > 1 || come[c.new] > 1) {
			out = append(out, Touch{Status: "D", Path: c.From}, Touch{Status: "A", Path: c.Path})
			continue
		}
		out = append(out, c.Touch)
	}
	slices.SortFunc(out, func(a, b Touch) int {
		if c := wire.Compare(a.Path, b.Path); c != 0 {
			return c
		}
		return wire.Compare(a.Status, b.Status)
	})
	return out
}

var person = regexp.MustCompile(`^(?:author|committer) (.*?) ?<([^<>]*)>`)

func parseCommit(text string) (parents, people []string, subject string) {
	head, message, _ := strings.Cut(text, "\n\n")
	for line := range strings.SplitSeq(head, "\n") {
		if p, ok := strings.CutPrefix(line, "parent "); ok {
			parents = append(parents, p)
		} else if m := person.FindStringSubmatch(line); m != nil {
			account, _, _ := strings.Cut(m[2], "@")
			if _, login, ok := strings.Cut(account, "+"); ok {
				people = append(people, login)
			}
			people = append(people, m[1], account)
		}
	}
	if parents == nil {
		parents = []string{}
	}
	for line := range strings.SplitSeq(strings.TrimLeft(message, "\r\n\t "), "\n") {
		if strings.TrimSpace(line) == "" || len(subject) > 4096 {
			break
		}
		subject += " " + line
	}
	if len(subject) > 4096 {
		subject = subject[:4096]
	}
	return parents, people, strings.TrimSpace(strings.ToValidUTF8(subject, "\ufffd"))
}

const hidden = "[name]"

var (
	address    = regexp.MustCompile(`[^\s<>"'(),;:@]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}`)
	mention    = regexp.MustCompile(`(^|[^\w])@[A-Za-z0-9][\w-]*`)
	pullOwner  = regexp.MustCompile(`^(Merge pull request #\d+ from )[^/\s]+/`)
	mergeOwner = regexp.MustCompile(`^(Merge .* of )\S+`)
)

// hideNames takes the people out of the subjects: those of the commit itself, full names of anyone in the history, mentions,
// addresses, and the owners in the subjects that GitHub and Git write for a merge.
func hideNames(all []Commit, read []int, people [][]string) {
	full := []string{}
	for _, list := range people {
		for _, p := range list {
			if strings.Contains(p, " ") {
				full = append(full, p)
			}
		}
	}
	slices.Sort(full)
	full = slices.Compact(full)
	for k, i := range read {
		s := address.ReplaceAllString(all[i].Subject, hidden)
		s = pullOwner.ReplaceAllString(s, "${1}"+hidden+"/")
		s = mergeOwner.ReplaceAllString(s, "${1}"+hidden)
		s = mention.ReplaceAllString(s, "${1}"+hidden)
		own := slices.Concat(people[k], full)
		slices.SortStableFunc(own, func(a, b string) int { return len(b) - len(a) })
		for _, p := range own {
			// "GitHub" and "noreply" are no people.
			if utf8.RuneCountInString(p) >= 2 && !strings.EqualFold(p, "github") && !strings.EqualFold(p, "noreply") {
				s = hideWord(s, p)
			}
		}
		all[i].Subject = s
	}
}

func hideWord(s, word string) string {
	if !strings.Contains(strings.ToLower(s), strings.ToLower(word)) {
		return s
	}
	re, err := regexp.Compile(`(?i)` + regexp.QuoteMeta(word))
	if err != nil {
		return hidden
	}
	letter := func(r rune) bool { return unicode.IsLetter(r) || unicode.IsDigit(r) }
	var b strings.Builder
	done := 0
	for _, m := range re.FindAllStringIndex(s, -1) {
		before, _ := utf8.DecodeLastRuneInString(s[:m[0]])
		after, _ := utf8.DecodeRuneInString(s[m[1]:])
		if letter(before) || letter(after) {
			continue
		}
		b.WriteString(s[done:m[0]] + hidden)
		done = m[1]
	}
	return b.String() + s[done:]
}
