package repair

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// decisionMS is how long a signed review counts. The store uses it at once, and the policy of an authority can refuse a longer one.
const decisionMS = 10 * 60_000

// connection is what the command uses to work: who allows it, who takes part, and who signs. Without authenticate the store marks every
// review as not authenticated.
type connection struct {
	authority    bridge.Authority
	leases       bridge.Leases
	actors       Actors
	authenticate orchestration.Authenticate
	sign         func(ctx context.Context, value any, about orchestration.Asked, by orchestration.Actor) (any, error)
}

// unconnected explains a failure and refuses to seal a patch.
func unconnected(a bridge.Authority, l bridge.Leases) *connection {
	return &connection{authority: a, leases: l, actors: Actors{
		Lead: tool("lead", "lead-orchestrator"), Writer: tool("writer", "typescript-cloudflare-engineer"), Verifier: tool("verifier", "test-simulation-engineer"), Security: tool("security", "security-reviewer"),
	}}
}

// connect uses the authority that the host configured, or none.
func connect(env wire.Env) (*connection, error) {
	h, err := bridge.ReadHost(env)
	if err != nil {
		return nil, err
	}
	c := unconnected(bridge.None{}, bridge.None{})
	if h == nil {
		return c, nil
	}
	parts := map[string]*orchestration.Actor{"lead": &c.actors.Lead, "writer": &c.actors.Writer, "verifier": &c.actors.Verifier, "security": &c.actors.Security}
	issuers := map[string]string{}
	for name, a := range parts {
		x, ok := h.Actors[name]
		if !ok || len(h.Actors) != len(parts) {
			return nil, wire.Fail(wire.Usage, "authority_host_not_valid", "actors")
		}
		a.ID, a.Kind = x.ID, x.Kind
		issuers[x.ID] = x.Issuer
	}
	worker, decisions := h.Service("worker"), h.Service("host")
	facts := orchestration.Host{Actor: c.actors.Lead.ID, Purpose: h.Purpose, Issue: func(string) int64 { return h.Issue }}
	c.authority, c.leases, c.authenticate = worker, worker, orchestration.AskAuthority(decisions, facts)
	c.sign = func(ctx context.Context, v any, about orchestration.Asked, by orchestration.Actor) (any, error) {
		if about.Purpose == orchestration.PurposeReceipt {
			return v, nil // the signed decision covers its digest
		}
		d, ok := v.(Decision)
		from, valid := wire.UTCMillis(d.DecidedAt)
		if !ok || !valid {
			return nil, wire.Fail(wire.Usage, "decision_not_valid")
		}
		d.ExpiresAt = wire.FormatUTC(from + decisionMS)
		return decisions.SignDecision(ctx, facts.Request(about), issuers[by.ID], d)
	}
	return c, nil
}
