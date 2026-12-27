package githubsnapshot

import (
	"context"
	json "encoding/json/v2"
	"errors"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type parityPlan struct {
	Scope     Scope           `json:"scope"`
	Profile   string          `json:"profile"`
	Budget    any             `json:"budget"`
	MaxAgeMs  float64         `json:"maxAgeMs"`
	At        string          `json:"at"`
	Ownership *wire.Ownership `json:"ownership"`
	Tasks     []ActiveTask    `json:"tasks"`
	Unknown   []string        `json:"unknown"`
}

type parityCase struct {
	Query struct {
		Issue     int64      `json:"issue"`
		Pull      *int64     `json:"pull"`
		Required  []Required `json:"required"`
		Artifacts []string   `json:"artifacts"`
		Queue     *string    `json:"queue"`
	} `json:"query"`
	Log []struct {
		URL         string            `json:"u"`
		Conditional bool              `json:"c"`
		Revalidated bool              `json:"r"`
		Status      int               `json:"s"`
		Headers     map[string]string `json:"h"`
		Body        int               `json:"b"`
		At          string            `json:"t"`
	} `json:"log"`
	Plan            parityPlan `json:"plan"`
	RecordingSHA256 string     `json:"recording_sha256"`
	RecordingDigest string     `json:"recording_digest"`
	ReplayedSHA256  string     `json:"replayed_sha256"`
	Error           string     `json:"error"`
	SnapshotDigest  string     `json:"snapshot_digest"`
	PacketError     string     `json:"packet_error"`
	PacketDigest    string     `json:"packet_digest"`
	Status          string     `json:"status"`
	Reasons         any        `json:"reasons"`
	Snapshot        any        `json:"snapshot"` // only in a large local file
	Packet          any        `json:"packet"`
}

func failure(err error) string {
	if e := new(wire.Error); errors.As(err, &e) {
		return string(e.Kind) + ":" + e.Code
	}
	return "untyped"
}

func same(a, b any) bool {
	x, e1 := wire.Digest(a)
	y, e2 := wire.Digest(b)
	return e1 == nil && e2 == nil && x == y
}

// Recordings, snapshots, packets and refusals must be the bytes of the first implementation.
// DSI_GITHUB_VECTORS names a larger local file in the same format.
func TestSnapshotsMatchTheFirstImplementation(t *testing.T) {
	file := "testdata/snapshot.v1.json"
	if f := os.Getenv("DSI_GITHUB_VECTORS"); f != "" {
		file = f
	}
	b, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Source string       `json:"source"`
		API    string       `json:"at_api"`
		Bodies []string     `json:"bodies"`
		Cases  []parityCase `json:"cases"`
		Links  []struct {
			Text   string  `json:"text"`
			Closes []int64 `json:"closes"`
			Refs   []int64 `json:"refs"`
		} `json:"links"`
	}
	if err := json.Unmarshal(b, &v); err != nil || len(v.Cases) < 200 || len(v.Links) < 500 {
		t.Fatal(err, len(v.Cases), len(v.Links))
	}
	bad := 0
	differ := func(i int, what string, got, want any) {
		if bad++; bad < 8 {
			t.Errorf("case %d %s\n got %v\nwant %v", i, what, got, want)
		}
	}
	for i, l := range v.Links {
		if got := Links("example/app", l.Text); !slices.Equal(got.Closes, l.Closes) || !slices.Equal(got.Refs, l.Refs) {
			differ(i, "links "+strings.ToValidUTF8(l.Text, "?"), got, l)
		}
	}
	var before *Packet
	for i, c := range v.Cases {
		log := make(Recording, len(c.Log))
		for k, e := range c.Log {
			log[k] = Exchange{v.API + e.URL, e.Conditional, e.Revalidated, e.Status, e.Headers, text(v.Bodies[e.Body]), e.At}
		}
		raw, err := log.Bytes()
		if err != nil || wire.SHA256Hex(raw) != c.RecordingSHA256 {
			differ(i, "stored recording", string(raw), err)
		}
		if d, err := wire.Digest(log); err != nil || d != c.RecordingDigest {
			differ(i, "recording digest", d, err)
		}
		if read, err := ReadRecording(raw); err != nil || !same(read, log) {
			differ(i, "reading a recording", err, nil)
		}
		var again Recorder
		client, err := NewClient("example/app", again.Record(log.Replay(), nil), Options{})
		if err != nil {
			t.Fatal(err)
		}
		q := c.Query
		s, err := Collect(context.Background(), client, Query{q.Issue, q.Pull, q.Required, q.Artifacts, q.Queue})
		var packet *Packet
		if err != nil || c.Error != "" {
			if err == nil || failure(err) != c.Error {
				differ(i, "refusal", err, c.Error)
			}
			before = nil
			continue
		}
		if d, err := s.Digest(); err != nil || d != c.SnapshotDigest {
			x, _ := wire.Canonical(s)
			y, _ := wire.Canonical(c.Snapshot)
			differ(i, "snapshot", string(x), string(y))
		}
		if raw, err := again.Recording().Bytes(); err != nil || wire.SHA256Hex(raw) != c.ReplayedSHA256 {
			differ(i, "order of the requests", string(raw), err)
		}
		around := Around{c.Plan.At, c.Plan.MaxAgeMs, c.Plan.Ownership, c.Plan.Tasks}
		p, d, err := BuildPacket(s, Plan{around, c.Plan.Scope, c.Plan.Profile, c.Plan.Budget, c.Plan.Unknown})
		switch {
		case err != nil || c.PacketError != "":
			if err == nil || failure(err) != c.PacketError {
				differ(i, "packet refusal", err, c.PacketError)
			}
		case d != c.PacketDigest || p.Status != c.Status:
			x, _ := wire.Canonical(p)
			y, _ := wire.Canonical(c.Packet)
			differ(i, "packet", string(x), string(y))
		default:
			packet = &p
		}
		if (before != nil) != (c.Reasons != nil) {
			differ(i, "chain of packets", before != nil, c.Reasons)
		} else if before != nil {
			var got any
			if got, err = Invalidations(*before, s, around); err != nil {
				got = failure(err)
			}
			if !same(got, c.Reasons) {
				differ(i, "invalidations", got, c.Reasons)
			}
		}
		before = packet
	}
	if bad > 0 {
		t.Errorf("%d differences in %d cases", bad, len(v.Cases))
	}
}

// DSI_GITHUB_VERDICTS names a larger local file in the same format.
func TestVerdictsMatchTheFirstImplementation(t *testing.T) {
	file := "testdata/verdict.v1.json"
	if f := os.Getenv("DSI_GITHUB_VERDICTS"); f != "" {
		file = f
	}
	b, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Source string `json:"source"`
		Cases  []struct {
			Input struct {
				SHA      string     `json:"sha"`
				Event    string     `json:"event"`
				Required []Required `json:"required"`
				Complete bool       `json:"complete"`
				Runs     []struct {
					Run  Run `json:"run"`
					Jobs struct {
						Items    []Job `json:"items"`
						Complete bool  `json:"complete"`
					} `json:"jobs"`
				} `json:"runs"`
			} `json:"input"`
			Digest string `json:"digest"`
			Result string `json:"result"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(b, &v); err != nil || len(v.Cases) < 150 {
		t.Fatal(err, len(v.Cases))
	}
	bad := 0
	for i, c := range v.Cases {
		in := VerdictInput{SHA: c.Input.SHA, Event: c.Input.Event, Required: c.Input.Required, Complete: c.Input.Complete}
		for _, r := range c.Input.Runs {
			in.Runs = append(in.Runs, RunJobs{r.Run, r.Jobs.Items, r.Jobs.Complete})
		}
		got := Verdict(in)
		if d, err := wire.Digest(got); err != nil || d != c.Digest || got.Result != c.Result {
			if bad++; bad < 4 {
				t.Errorf("case %d: %+v, want %s", i, got, c.Result)
			}
		}
	}
	if bad > 0 {
		t.Errorf("%d of %d differ", bad, len(v.Cases))
	}
}
