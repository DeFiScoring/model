package githubsnapshot

import "testing"

// SyntheticPacket is a plan from the synthetic world, for tests that need this package and the scheduler, which imports it.
func SyntheticPacket(t testing.TB) Packet { t.Helper(); return packetOf(t, mkWorld()) }
