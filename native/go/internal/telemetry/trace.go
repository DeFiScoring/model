package telemetry

import (
	"bufio"
	"cmp"
	"context"
	"errors"
	"io"
	"math"
	"os"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// ReportSchema names the report of the trace command.
const ReportSchema = "dsi.trace-report.v1"

// Records are untrusted, so everything has a limit. A longer line is unreadable. More records or groups end the command, because a
// report about a part would look like one about everything.
const (
	maxRecordLine = 16 << 10
	maxLines      = 2_000_000
	maxGroups     = 2000
	maxNamed      = 5 // tasks for each failure, and lines that nobody could read
	maxMillis     = 1e12
)

// Step says how often one step or call ended how, and how long it took. The times include the ones that failed.
type Step struct {
	Kind    string `json:"kind"` // task or call
	Name    string `json:"name"`
	Count   int    `json:"count"`
	OK      int    `json:"ok"`
	Refused int    `json:"refused"`
	Failed  int    `json:"failed"`
	P50MS   int64  `json:"p50_ms"`
	P95MS   int64  `json:"p95_ms"`
	MaxMS   int64  `json:"max_ms"`
	// For calls: the wait for a free place, and the largest question and answer.
	WaitedP95MS int64 `json:"waited_p95_ms,omitzero"`
	MaxBytesIn  int64 `json:"max_bytes_in,omitzero"`
	MaxBytesOut int64 `json:"max_bytes_out,omitzero"`
}

// Failure is one way in which one step ended badly. Tasks names the first ones.
type Failure struct {
	Kind    string   `json:"kind"`
	Name    string   `json:"name"`
	Outcome string   `json:"outcome"`
	Code    string   `json:"code"`
	Count   int      `json:"count"`
	Tasks   []string `json:"tasks"`
	FirstAt string   `json:"first_at"`
	LastAt  string   `json:"last_at"`
}

// Report is what the records say. Unreadable lines are counted and named by their number, never shown.
type Report struct {
	Schema          string    `json:"schema"`
	Records         int       `json:"records"`
	Unreadable      int       `json:"unreadable"`
	UnreadableLines []int     `json:"unreadable_lines"`
	From            string    `json:"from"`
	To              string    `json:"to"`
	Steps           []Step    `json:"steps"`
	Failures        []Failure `json:"failures"`
}

// record is one line of either kind.
type record struct {
	at             string
	kind, name     string
	task           string
	outcome, code  string
	took, waited   int64
	bytesIn, bytes int64
}

var (
	idRE   = regexp.MustCompile(`^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$`)
	nameRE = regexp.MustCompile(`^[a-z][a-z0-9_]{0,63}(?:\.[a-z][a-z0-9_]{0,63}){0,3}$`)
	runRE  = regexp.MustCompile(`^[A-Za-z0-9-]{0,64}$`)
)

func isID(s string) bool { return s == "" || len(s) <= 200 && idRE.MatchString(s) }

// The members that slog adds and the ones of each kind. A line with fewer or other members is not one of ours.
type head struct {
	Time       string `json:"time"`
	Level      string `json:"level"`
	Msg        string `json:"msg"`
	At         string `json:"at"`
	Task       string `json:"task"`
	Outcome    string `json:"outcome"`
	Code       string `json:"code"`
	DurationMS int64  `json:"duration_ms"`
}

type taskLine struct {
	head
	Trace   string `json:"trace"` // of one run
	Attempt int64  `json:"attempt"`
	Token   int64  `json:"token"`
	Step    string `json:"step"`
	Key     string `json:"key"` // text of the caller, so the report never shows it
}

type callLine struct {
	head
	Request  string `json:"request"`
	Method   string `json:"method"`
	WaitedMS int64  `json:"waited_ms"`
	BytesIn  int64  `json:"bytes_in"`
	BytesOut int64  `json:"bytes_out"`
}

var members = map[string]int{taskRecord: 13, callRecord: 13}

func parse(line []byte) (r record, ok bool) {
	v, err := wire.Parse(line)
	o, isObject := v.(map[string]any)
	kind, _ := o["msg"].(string)
	if err != nil || !isObject || len(o) != members[kind] {
		return r, false
	}
	var h head
	switch kind {
	case taskRecord:
		var t taskLine
		if wire.Decode(line, &t) != nil || !runRE.MatchString(t.Trace) || t.Attempt < 0 || t.Token < 0 || len(t.Key) > 1000 {
			return r, false
		}
		h, r = t.head, record{name: t.Step}
	case callRecord:
		var c callLine
		if wire.Decode(line, &c) != nil || c.Request == "" || !isID(c.Request) || !millis(c.WaitedMS) || c.BytesIn < 0 || c.BytesOut < 0 {
			return r, false
		}
		h, r = c.head, record{name: c.Method, waited: c.WaitedMS, bytesIn: c.BytesIn, bytes: c.BytesOut}
	}
	ms, isTime := wire.UTCMillis(h.At)
	well := h.Outcome == "ok" && h.Code == "" || (h.Outcome == "refused" || h.Outcome == "failed") && wire.IsReason(h.Code)
	if !isTime || !well || !nameRE.MatchString(r.name) || !isID(h.Task) || !millis(h.DurationMS) {
		return r, false
	}
	r.at, r.kind, r.task, r.outcome, r.code, r.took = wire.FormatUTC(ms), kind, h.Task, h.Outcome, h.Code, h.DurationMS
	return r, true
}

func millis(n int64) bool { return n >= 0 && n <= maxMillis }

type group struct {
	Step
	took, waited []int64
}

type (
	groupKey   struct{ kind, name string }
	failureKey struct{ kind, name, outcome, code string }
)

// Summary collects records. The zero value is ready to use.
type Summary struct {
	report Report
	groups map[groupKey]*group
	failed map[failureKey]*Failure
	lines  int
}

// Read adds the records of one stream. It does not keep a line.
func (s *Summary) Read(ctx context.Context, from io.Reader) error {
	if s.groups == nil {
		s.groups, s.failed = map[groupKey]*group{}, map[failureKey]*Failure{}
	}
	in := bufio.NewReaderSize(from, maxRecordLine)
	for {
		if ctx.Err() != nil {
			return wire.Fail(wire.Unavailable, "cancelled")
		}
		line, err := in.ReadSlice('\n')
		long := false
		for errors.Is(err, bufio.ErrBufferFull) {
			long = true
			_, err = in.ReadSlice('\n')
			if ctx.Err() != nil {
				return wire.Fail(wire.Unavailable, "cancelled")
			}
		}
		if err != nil && !errors.Is(err, io.EOF) {
			return wire.Fail(wire.Unavailable, "records_not_readable")
		}
		if len(line) > 0 || long {
			if s.lines++; s.lines > maxLines {
				return wire.Fail(wire.Usage, "too_many_records")
			}
			r, ok := record{}, false
			if !long {
				r, ok = parse(line)
			}
			if ok {
				err := s.add(r)
				if err != nil {
					return err
				}
			} else {
				s.report.Unreadable++
				if len(s.report.UnreadableLines) < maxNamed {
					s.report.UnreadableLines = append(s.report.UnreadableLines, s.lines)
				}
			}
		}
		if err != nil {
			return nil
		}
	}
}

func (s *Summary) add(r record) error {
	s.report.Records++
	if s.report.From == "" || r.at < s.report.From {
		s.report.From = r.at
	}
	s.report.To = max(s.report.To, r.at)
	g := s.groups[groupKey{r.kind, r.name}]
	if g == nil {
		g = &group{Step: Step{Kind: r.kind, Name: r.name}}
		s.groups[groupKey{r.kind, r.name}] = g
	}
	g.Count++
	g.took = append(g.took, r.took)
	if r.kind == callRecord {
		g.waited = append(g.waited, r.waited)
		g.MaxBytesIn, g.MaxBytesOut = max(g.MaxBytesIn, r.bytesIn), max(g.MaxBytesOut, r.bytes)
	}
	if r.outcome == "ok" {
		g.OK++
	} else {
		if r.outcome == "refused" {
			g.Refused++
		} else {
			g.Failed++
		}
		k := failureKey{r.kind, r.name, r.outcome, r.code}
		f := s.failed[k]
		if f == nil {
			f = &Failure{Kind: r.kind, Name: r.name, Outcome: r.outcome, Code: r.code, Tasks: []string{}, FirstAt: r.at}
			s.failed[k] = f
		}
		f.Count++
		f.FirstAt, f.LastAt = min(f.FirstAt, r.at), max(f.LastAt, r.at)
		if r.task != "" && len(f.Tasks) < maxNamed && !slices.Contains(f.Tasks, r.task) {
			f.Tasks = append(f.Tasks, r.task)
		}
	}
	if len(s.groups)+len(s.failed) > maxGroups {
		return wire.Fail(wire.Usage, "too_many_kinds_of_records")
	}
	return nil
}

// percentile takes the nearest rank of sorted values.
func percentile(sorted []int64, p float64) int64 {
	if len(sorted) == 0 {
		return 0
	}
	return sorted[int(math.Ceil(p*float64(len(sorted))))-1]
}

// Report sums up what was read so far. The most frequent failure comes first.
func (s *Summary) Report() Report {
	r := s.report
	r.Schema, r.Steps, r.Failures, r.UnreadableLines = ReportSchema, []Step{}, []Failure{}, append([]int{}, r.UnreadableLines...)
	for _, g := range s.groups {
		slices.Sort(g.took)
		slices.Sort(g.waited)
		x := g.Step
		x.P50MS, x.P95MS, x.MaxMS, x.WaitedP95MS = percentile(g.took, 0.5), percentile(g.took, 0.95), percentile(g.took, 1), percentile(g.waited, 0.95)
		r.Steps = append(r.Steps, x)
	}
	for _, f := range s.failed {
		r.Failures = append(r.Failures, *f)
	}
	slices.SortFunc(r.Steps, func(a, b Step) int { return cmp.Or(strings.Compare(a.Kind, b.Kind), strings.Compare(a.Name, b.Name)) })
	slices.SortFunc(r.Failures, func(a, b Failure) int {
		return cmp.Or(cmp.Compare(b.Count, a.Count), strings.Compare(a.Kind, b.Kind), strings.Compare(a.Name, b.Name), strings.Compare(a.Outcome, b.Outcome), strings.Compare(a.Code, b.Code))
	})
	return r
}

// Command prints a report about records in files or on standard input. It ends with the code for "failed" when a line was not
// readable, because the report then misses something.
var Command = wire.Command{
	Name:    "trace",
	Summary: "Failures and times from the records of tasks and service calls: trace [FILE...], or records on standard input",
	Run: func(ctx context.Context, args []string, out wire.IO) (int, error) {
		var s Summary
		if len(args) == 0 {
			if err := s.Read(ctx, out.In); err != nil {
				return 0, err
			}
		}
		for _, name := range args {
			if strings.HasPrefix(name, "-") {
				return 0, wire.Fail(wire.Usage, "invalid_arguments")
			}
			if err := readFile(ctx, &s, name); err != nil {
				return 0, err
			}
		}
		b, err := wire.Pretty(s.Report())
		if err != nil {
			return 0, err
		}
		if _, err := out.Out.Write(b); err != nil {
			return 0, wire.Fail(wire.Unavailable, "output_not_writable")
		}
		if s.report.Unreadable > 0 {
			return wire.Exit[wire.Failed], nil
		}
		return 0, nil
	},
}

func readFile(ctx context.Context, s *Summary, name string) error {
	f, err := os.Open(name)
	if err != nil {
		return wire.Fail(wire.Unavailable, "records_not_readable")
	}
	defer func() { _ = f.Close() }()
	return s.Read(ctx, f)
}
