package githubsnapshot

import (
	"context"
	json "encoding/json/v2"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command is "github". Only record uses the network, and only when the caller says so.
var Command = wire.Command{
	Name:    "github",
	Summary: "Read-only GitHub evidence: github record|packet|check --request FILE [--recording FILE] [--previous FILE] [--packet FILE] [--tasks FILE] [--at UTC] [--allow-network]",
	Run: func(ctx context.Context, args []string, io wire.IO) (int, error) {
		return command{io: io, trip: http.DefaultTransport, now: time.Now}.run(ctx, args)
	},
}

type command struct {
	io   wire.IO
	trip http.RoundTripper
	now  func() time.Time
}

// request is a dsi.github-request.v1 file.
type request struct {
	Schema    string     `json:"schema"`
	Repo      string     `json:"repo"`
	Issue     int64      `json:"issue"`
	Pull      *int64     `json:"pull"`
	Required  []Required `json:"required"`
	Artifacts []string   `json:"artifacts"`
	Queue     *string    `json:"queue"`
	Scope     struct {
		Read    *[]string `json:"read"`
		Write   *[]string `json:"write"`
		Exclude *[]string `json:"exclude"`
	} `json:"scope"`
	Profile   string  `json:"profile"`
	Budget    any     `json:"budget"`
	MaxAgeMs  float64 `json:"max_age_ms"`
	Ownership string  `json:"ownership"` // a path
}

func readJSON(file string) ([]byte, error) {
	b, err := os.ReadFile(file) //nolint:gosec // the caller names its own files
	if err == nil {
		_, err = wire.Parse(b)
	}
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	return b, nil
}

var workflowForm = regexp.MustCompile(`^\.github/workflows/[\w.-]+$`)

func readRequest(file string) (r request, err error) {
	if file == "" {
		return r, wire.Fail(wire.Usage, "request_required")
	}
	b, err := readJSON(file)
	if err != nil {
		return r, err
	}
	if err := wire.Decode(b, &r); err != nil || r.Schema != "dsi.github-request.v1" || r.Issue == 0 || !(r.MaxAgeMs > 0) || r.Scope.Read == nil || r.Scope.Write == nil || r.Scope.Exclude == nil {
		return r, wire.Fail(wire.Usage, "bad_request")
	}
	if slices.ContainsFunc(r.Required, func(c Required) bool { return c.Name == "" || !workflowForm.MatchString(c.Workflow) }) {
		return r, wire.Fail(wire.Usage, "bad_required_check")
	}
	return r, nil
}

var valued = []string{"request", "recording", "previous", "tasks", "packet", "at"}

func parseArgs(args []string) (action string, v map[string]string, network bool, err error) {
	v = map[string]string{}
	bad := wire.Fail(wire.Usage, "bad_arguments")
	var words []string
	for i := 0; i < len(args); i++ {
		name, long := strings.CutPrefix(args[i], "--")
		if !long {
			if strings.HasPrefix(args[i], "-") {
				return "", nil, false, bad
			}
			words = append(words, args[i])
			continue
		}
		name, value, joined := strings.Cut(name, "=")
		if name == "allow-network" && !joined {
			network = true
			continue
		}
		if !slices.Contains(valued, name) {
			return "", nil, false, bad
		}
		if !joined {
			if i++; i >= len(args) || strings.HasPrefix(args[i], "-") {
				return "", nil, false, bad
			}
			value = args[i]
		}
		v[name] = value
	}
	if len(words) == 0 || !slices.Contains([]string{"record", "packet", "check"}, words[0]) {
		return "", nil, false, wire.Fail(wire.Usage, "unknown_action", "record, packet or check")
	}
	return words[0], v, network, nil
}

func (c command) run(ctx context.Context, args []string) (int, error) {
	action, v, network, err := parseArgs(args)
	if err != nil {
		return 0, err
	}
	r, err := readRequest(v["request"])
	if err != nil {
		return 0, err
	}
	if action == "record" {
		if !network {
			return 0, wire.Fail(wire.Refused, "network_not_allowed", "pass --allow-network to read api.github.com")
		}
		return 0, c.record(ctx, r, v["previous"])
	}
	if v["recording"] == "" {
		return 0, wire.Fail(wire.Usage, "recording_required")
	}
	rec, err := readRecording(v["recording"])
	if err != nil {
		return 0, err
	}
	s, err := r.collect(ctx, rec.Replay(), nil)
	if err != nil {
		return 0, err
	}
	around, unknown, err := c.around(r, v)
	if err != nil {
		return 0, err
	}
	if action == "packet" {
		p, _, err := BuildPacket(s, Plan{Around: around, Scope: Scope{*r.Scope.Read, *r.Scope.Write, *r.Scope.Exclude}, Profile: r.Profile, Budget: r.Budget, Unknown: unknown})
		if err != nil {
			return 0, err
		}
		if p.Status != "ready" {
			return wire.Exit[wire.Refused], c.print(p)
		}
		return 0, c.print(p)
	}
	if v["packet"] == "" {
		return 0, wire.Fail(wire.Usage, "packet_required")
	}
	b, err := readJSON(v["packet"])
	if err != nil {
		return 0, err
	}
	var p Packet
	if wire.Decode(b, &p) != nil {
		return 0, wire.Fail(wire.Usage, "bad_packet")
	}
	reasons, err := Invalidations(p, s, around)
	if err != nil {
		return 0, err
	}
	code := 0
	if len(reasons) > 0 {
		code = wire.Exit[wire.Drift]
	}
	return code, c.print(struct {
		Valid   bool     `json:"valid"`
		Reasons []string `json:"reasons"`
	}{len(reasons) == 0, reasons})
}

func (r request) collect(ctx context.Context, t Transport, cache *Cache) (Snapshot, error) {
	client, err := NewClient(r.Repo, t, Options{Cache: cache})
	if err != nil {
		return Snapshot{}, err
	}
	return Collect(ctx, client, Query{r.Issue, r.Pull, r.Required, r.Artifacts, r.Queue})
}

func readRecording(file string) (Recording, error) {
	b, err := os.ReadFile(file) //nolint:gosec // the caller names its own files
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	return ReadRecording(b)
}

// around reads what else the plan can collide with. What the caller did not give is named as unknown.
func (c command) around(r request, v map[string]string) (a Around, unknown []string, err error) {
	a = Around{At: v["at"], MaxAgeMs: r.MaxAgeMs}
	if a.At == "" {
		a.At = wire.FormatUTC(c.now().UnixMilli())
	}
	if r.Ownership == "" {
		unknown = append(unknown, "ownership_unknown")
	} else {
		b, err := readJSON(r.Ownership)
		if err != nil {
			return a, nil, err
		}
		a.Ownership = &wire.Ownership{}
		if json.Unmarshal(b, a.Ownership) != nil { // the map also has notes for people
			return a, nil, wire.Fail(wire.Usage, "bad_ownership")
		}
		if err := a.Ownership.Check(); err != nil {
			return a, nil, err
		}
	}
	if v["tasks"] == "" {
		return a, append(unknown, "active_tasks_unknown"), nil
	}
	b, err := readJSON(v["tasks"])
	if err != nil {
		return a, nil, err
	}
	value, _ := wire.Parse(b) // readJSON has parsed it
	tasks, ok := value.([]any)
	if !ok {
		return a, nil, wire.Fail(wire.Usage, "bad_tasks")
	}
	for _, t := range tasks {
		if err := wire.AssertContract("task", t); err != nil {
			return a, nil, err
		}
	}
	if json.Unmarshal(b, &a.Tasks) != nil {
		return a, nil, wire.Fail(wire.Usage, "bad_tasks")
	}
	return a, unknown, nil
}

func (c command) print(v any) error {
	b, err := wire.Pretty(v)
	if err == nil {
		_, err = c.io.Out.Write(b)
	}
	return err
}

// record reads GitHub once and stores the answers under their digest.
func (c command) record(ctx context.Context, r request, previous string) error {
	cache := &Cache{}
	if previous != "" {
		old, err := readRecording(previous)
		if err != nil {
			return err
		}
		cache = old.Cache()
	}
	var log Recorder
	live := HTTP(HTTPOptions{Token: c.io.Env("DSI_GITHUB_READ_TOKEN"), Trip: c.trip, Now: c.now})
	s, err := r.collect(ctx, log.Record(Retry(live, Backoff{}), cache), cache)
	if err != nil {
		return err
	}
	rec := log.Recording()
	if err := checkRecordedFiles(rec); err != nil {
		return err
	}
	name, err := wire.Digest(rec)
	if err != nil {
		return err
	}
	digest, err := s.Digest()
	if err != nil {
		return err
	}
	dir, err := wire.StoreDir("github", c.io.Env)
	if err != nil {
		return err
	}
	b, err := rec.Bytes()
	if err != nil {
		return err
	}
	file := filepath.Join(dir, name+".json")
	if err := writeNew(file, b); err != nil {
		return wire.Fail(wire.Unavailable, "recording_not_stored")
	}
	same := 0
	for _, e := range rec {
		if e.Revalidated {
			same++
		}
	}
	return c.print(map[string]any{"recording": file, "responses": len(rec), "not_modified": same, "snapshot_digest": digest})
}

// checkRecordedFiles keeps inline patches for held paths out of new recordings, including cached pages returned as 304.
func checkRecordedFiles(rec Recording) error {
	for _, e := range rec {
		path, _, _ := strings.Cut(e.URL, "?")
		if e.Status != http.StatusOK || !strings.HasSuffix(path, "/files") {
			continue
		}
		var files []struct {
			Name     string `json:"filename"`
			Previous string `json:"previous_filename"`
		}
		if err := json.Unmarshal([]byte(e.Body), &files); err != nil || files == nil {
			return errShape
		}
		for _, f := range files {
			if f.Name == "" {
				return errShape
			}
			if evalpath.Held(f.Name) || evalpath.Held(f.Previous) {
				return wire.Fail(wire.Refused, "evaluation_files_in_recording")
			}
		}
	}
	return nil
}

// writeNew puts a whole file in place at once, readable by its owner only.
func writeNew(file string, b []byte) error {
	t, err := os.CreateTemp(filepath.Dir(file), ".recording-*") // mode 0600
	if err != nil {
		return err
	}
	_, err = t.Write(b)
	if err = errors.Join(err, t.Sync(), t.Close()); err == nil {
		err = os.Rename(t.Name(), file)
	}
	if err != nil {
		_ = os.Remove(t.Name())
	}
	return err
}
