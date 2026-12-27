package repair

import (
	"bytes"
	"errors"
	"io/fs"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Record is an earlier failure and what happened to it. A match is a hint for a person or a tool, never a patch to apply.
type Record struct {
	Signature      Signature `json:"signature"`
	Classification string    `json:"classification"`
	Outcome        string    `json:"outcome"` // verified, rejected, abstained, stopped or revoked
	Files          []string  `json:"files"`
	PatchDigest    *string   `json:"patch_digest"`
	Method         *string   `json:"method"`
	BaseSHA        string    `json:"base_sha"`
	At             string    `json:"at"`
}

type line struct {
	Digest string `json:"digest"`
	Row    Record `json:"row"`
}

var outcomes = []string{"verified", "rejected", "abstained", "stopped", "revoked"}

func historyFile(dir string) string { return filepath.Join(dir, "failures.jsonl") }

// Remember appends one record with its digest.
func Remember(dir string, r Record) (string, error) {
	if !slices.Contains(outcomes, r.Outcome) {
		return "", wire.Fail(wire.Usage, "bad_outcome")
	}
	digest, err := wire.Digest(r)
	if err != nil {
		return "", wire.Fail(wire.Usage, "record_not_canonical")
	}
	b, err := json.Marshal(line{digest, r})
	if err != nil {
		return "", wire.Fail(wire.Usage, "record_not_canonical")
	}
	f, err := os.OpenFile(historyFile(dir), os.O_WRONLY|os.O_APPEND|os.O_CREATE, 0o600)
	if err != nil {
		return "", wire.Fail(wire.Unavailable, "history_not_writable")
	}
	// One write for the whole line, so that two programs cannot mix theirs.
	_, err = f.Write(append(b, '\n'))
	if errors.Join(err, f.Close()) != nil {
		return "", wire.Fail(wire.Unavailable, "history_not_writable")
	}
	return digest, nil
}

// Recall returns the records that still match their digest. A damaged line is counted and never used.
func Recall(dir string) (rows []Record, damaged int, err error) {
	text, err := os.ReadFile(historyFile(dir))
	if errors.Is(err, fs.ErrNotExist) {
		return nil, 0, nil
	}
	if err != nil {
		return nil, 0, wire.Fail(wire.Unavailable, "history_not_readable")
	}
	for b := range bytes.SplitSeq(text, []byte{'\n'}) {
		if len(b) == 0 {
			continue
		}
		var l line
		if wire.Decode(b, &l) != nil {
			damaged++
			continue
		}
		if d, err := wire.Digest(l.Row); err != nil || d != l.Digest {
			damaged++
			continue
		}
		rows = append(rows, l.Row)
	}
	return rows, damaged, nil
}

// Hit is a similar earlier failure.
type Hit struct {
	Similarity float64 `json:"similarity"`
	Exact      bool    `json:"exact"`
	Record
}

var word = regexp.MustCompile(`[a-z_$][\w$]{2,}`)

func words(s Signature) map[string]bool {
	text := strings.Join([]string{s.File, s.Test, deref(s.At), deref(s.Code), s.Message}, " ")
	out := map[string]bool{}
	// The old lower case of this one letter is an i and a separate dot.
	for _, w := range word.FindAllString(strings.ToLower(strings.ReplaceAll(text, "\u0130", "i\u0307")), -1) {
		out[w] = true
	}
	return out
}

// Limits of Similar.
const (
	maxHits       = 5
	minSimilarity = 0.4
)

// Similar lists earlier failures, exact signatures first. A revoked patch hides every record of that patch.
func Similar(dir string, s Signature) (hits []Hit, damaged int, err error) {
	rows, damaged, err := Recall(dir)
	revoked := map[string]bool{}
	for _, r := range rows {
		if r.Outcome == "revoked" && r.PatchDigest != nil {
			revoked[*r.PatchDigest] = true
		}
	}
	a := words(s)
	for _, r := range rows {
		if r.Outcome == "revoked" || revoked[deref(r.PatchDigest)] {
			continue
		}
		h := Hit{1, r.Signature.Digest == s.Digest, r}
		if !h.Exact {
			b, both := words(r.Signature), 0
			for w := range a {
				if b[w] {
					both++
				}
			}
			h.Similarity = round4(float64(both) / math.Max(1, float64(len(a)+len(b)-both)))
		}
		if h.Similarity >= minSimilarity {
			hits = append(hits, h)
		}
	}
	slices.SortStableFunc(hits, func(x, y Hit) int {
		if x.Similarity != y.Similarity {
			if x.Similarity > y.Similarity {
				return -1
			}
			return 1
		}
		return wire.Compare(y.At, x.At)
	})
	return hits[:min(maxHits, len(hits))], damaged, err
}
