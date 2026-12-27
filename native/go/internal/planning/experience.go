package planning

import (
	"context"
	"slices"
)

// Memory is the planner's only way to engineering memory (#27). Lookup must check signatures itself.
type Memory interface {
	Lookup(ctx context.Context, q MemoryQuery) (*MemoryAnswer, error)
}

// MemoryQuery asks for entries about one repository. Fingerprint "" means that no symptom is known, and Environment nil that
// nobody described the environment.
type MemoryQuery struct {
	Repo        string
	AsOf        string
	Fingerprint string
	Environment any
}

// MemoryEntry is one verified entry as the memory gives it. Cause is the ID of the cause of a repair.
type MemoryEntry struct {
	ID                 string
	Kind               string
	Scope              []string
	Counterevidence    []string
	EnvironmentMatches *bool
	ReceiptDigests     []string
	DecisionDigest     *string
	Authenticated      bool
	Trust              string
	Status             string
	Cause              string
}

// MemoryAnswer holds the entries that match. History counts entries that are no longer valid.
type MemoryAnswer struct {
	Hits               []MemoryEntry
	History            int
	Withheld           int
	RevocationSequence int
}

// ExperienceEntry is one entry that a person can read before the work.
type ExperienceEntry struct {
	ID                 string   `json:"id"`
	Kind               string   `json:"kind"`
	Scope              []string `json:"scope"`
	Counterevidence    []string `json:"counterevidence"`
	EnvironmentMatches *bool    `json:"environment_matches"`
	ReceiptDigests     []string `json:"receipt_digests"`
	DecisionDigest     *string  `json:"decision_digest"`
}

// LeftOut counts the entries that are not shown, by reason.
type LeftOut struct {
	NotAuthenticated int `json:"not_authenticated"`
	OtherFiles       int `json:"other_files"`
	NoLongerValid    int `json:"no_longer_valid"`
	Withheld         int `json:"withheld"`
}

// Experience is what verified memory says about some files. Known false means that nobody looked, not that there is nothing.
type Experience struct {
	Known              bool              `json:"known"`
	Reason             *string           `json:"reason"`
	RevocationSequence *int              `json:"revocation_sequence,omitzero"`
	Entries            []ExperienceEntry `json:"entries"`
	// Ambiguous is true when one symptom has several causes. That is a question for a person.
	Ambiguous *bool    `json:"ambiguous,omitzero"`
	LeftOut   *LeftOut `json:"left_out"`
}

// PriorExperience reads verified entries about the paths that a plan touches. It never reads attempts, and it applies nothing.
func PriorExperience(ctx context.Context, m Memory, q MemoryQuery, paths []string) (*Experience, error) {
	if m == nil {
		return &Experience{Reason: ptr("memory_not_supplied"), Entries: []ExperienceEntry{}}, nil
	}
	found, err := m.Lookup(ctx, q)
	if err != nil {
		return nil, err
	}
	out := &Experience{Known: true, RevocationSequence: &found.RevocationSequence, Entries: []ExperienceEntry{}, LeftOut: &LeftOut{NoLongerValid: found.History, Withheld: found.Withheld}}
	causes := map[string]bool{}
	for _, h := range found.Hits {
		about := slices.ContainsFunc(h.Scope, func(s string) bool {
			return slices.ContainsFunc(paths, func(p string) bool { return overlaps(s, p) })
		})
		switch {
		case !h.Authenticated || h.Trust != "reviewed" || h.Status != "current":
			out.LeftOut.NotAuthenticated++
		case !about:
			out.LeftOut.OtherFiles++
		default:
			out.Entries = append(out.Entries, ExperienceEntry{h.ID, h.Kind, h.Scope, h.Counterevidence, h.EnvironmentMatches, h.ReceiptDigests, h.DecisionDigest})
			if h.Kind == "repair" {
				causes[h.Cause] = true
			}
		}
	}
	out.Ambiguous = ptr(len(causes) > 1)
	return out, nil
}
