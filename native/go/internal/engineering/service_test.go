//go:build authority

package engineering_test

import (
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The workbench seals a candidate with a lease and a grant of the real authority service (#114), and none after a halt.
func TestTheWorkbenchWithTheRealService(t *testing.T) {
	t.Parallel()
	const role = "typescript-cloudflare-engineer"
	w := servicetest.New(t, func(p servicetest.Object) {
		p["principals"].(servicetest.Object)[servicetest.Writer.ID].(servicetest.Object)["roles"] = []string{servicetest.Writer.Role, role}
	})
	p := placeFor(t, "kv_cache")
	real := func(o *WorkbenchOptions) {
		o.Authority, o.Leases, o.Clock = w.Remote("worker"), w.Remote("worker"), servicetest.Now
		o.Actors = repair.Actors{
			Lead: orchestration.Actor(servicetest.Host), Writer: orchestration.Actor{ID: servicetest.Writer.ID, Role: role, Kind: "model"},
			Verifier: orchestration.Actor(servicetest.Verifier), Security: orchestration.Actor(servicetest.Security),
		}
	}
	b := p.open(real)
	view := func(name string) *operations.View {
		v := p.view(name)
		v.Author = operations.Actor{ID: servicetest.Writer.ID, Role: role, Kind: "model"}
		return v
	}
	_, receipt := both(t, b, view("wf.one"))
	equal(t, receipt.Result, "passed")
	w.Halt()
	_, err := b.Tools().Prepare(t.Context(), view("wf.two"))
	equal(t, wire.CodeOf(err), "halted")
}
