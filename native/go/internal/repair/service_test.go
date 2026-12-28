//go:build authority

package repair

import (
	"context"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
)

// The policy of the test lets the synthetic writer also be the engineer that a repair of this language needs.
func bothRoles(p servicetest.Object) {
	p["principals"].(servicetest.Object)[servicetest.Writer.ID].(servicetest.Object)["roles"] = []string{servicetest.Writer.Role, writer.Role}
}

// A whole repair with the real authority service (#114): leases, grants and two signed reviews.
func TestARepairWithTheRealService(t *testing.T) {
	t.Parallel()
	w := servicetest.New(t, bothRoles)
	f := seeded(t, node(t), nil, nil)
	host := orchestration.Host{Actor: servicetest.Host.ID, Purpose: "delivery", Issue: func(string) int64 { return 122 }}
	f.Clock = servicetest.Now
	f.Store = openStore(t, orchestration.Options{Authenticate: orchestration.AskAuthority(w.Remote("host"), host)})
	f.Authority, f.Leases = w.Remote("worker"), w.Remote("worker")
	f.Actors = Actors{
		Lead: orchestration.Actor(servicetest.Host), Writer: orchestration.Actor{ID: servicetest.Writer.ID, Role: writer.Role, Kind: "model"},
		Verifier: orchestration.Actor(servicetest.Verifier), Security: orchestration.Actor(servicetest.Security),
	}
	f.Sign = func(_ context.Context, v any, about orchestration.Asked, by orchestration.Actor) (any, error) {
		d, ok := v.(Decision)
		if !ok {
			return v, nil // the decision covers the digest of the receipt
		}
		return w.Approve(host.Request(about), servicetest.By{Actor: bridge.Actor(by), Decision: servicetest.Object{"outcome": d.Outcome, "reason": d.Reason}}), nil
	}
	r := mustRepair(t, f.Options)
	same(t, "status", r.Status, "verified")
	reviews, err := f.Store.Reviews(t.Context(), *r.TaskID)
	if err != nil || len(reviews) != 2 || !reviews[0].Authenticated || !reviews[1].Authenticated {
		t.Error("not authenticated", reviews, err)
	}
	if open, _ := w.Command("status")["open"].([]any); len(open) != 0 {
		t.Error("work is still open at the authority", open)
	}
	w.Halt()
	_, err = Repair(t.Context(), f.Options)
	wantCode(t, err, "halted")
}
