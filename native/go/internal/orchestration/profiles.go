package orchestration

import (
	_ "embed"
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

//go:embed profiles.v1.json
var profileFile []byte

// Profile names a responsibility and its limits. It is no model and grants nothing.
type Profile struct {
	Work     []string `json:"work"`
	MayWrite bool     `json:"may_write"`
	Reviews  []string `json:"reviews"`
}

// Profiles are the known responsibilities by name.
var Profiles = func() map[string]Profile {
	var doc struct {
		Schema   string             `json:"schema"`
		Note     string             `json:"note"`
		Profiles map[string]Profile `json:"profiles"`
	}
	if err := wire.Decode(profileFile, &doc); err != nil || doc.Schema != "dsi.profiles.v1" {
		panic("orchestration: profiles are damaged")
	}
	return doc.Profiles
}()

var byWork = func() map[string]string {
	out := map[string]string{}
	for id, p := range Profiles {
		for _, w := range p.Work {
			if out[w] != "" {
				panic("orchestration: two profiles for one kind of work")
			}
			out[w] = id
		}
	}
	return out
}()

// ProfileFor is the one profile for a kind of work. Unknown work is an abstention. It is never sent to the nearest profile.
func ProfileFor(work, mode string) (string, error) {
	id, ok := byWork[work]
	if !ok {
		return "", wire.Fail(wire.Abstained, "unsupported_specialty")
	}
	if mode == Write && !Profiles[id].MayWrite {
		return "", wire.Fail(wire.Refused, "profile_cannot_write", id)
	}
	return id, nil
}

// MayReview tells whether a role may give this kind of review.
func MayReview(role, kind string) bool { return slices.Contains(Profiles[role].Reviews, kind) }
