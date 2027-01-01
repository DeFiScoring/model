package engineering

import (
	"os"
	"path/filepath"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file starts the Python program of the operator. One process answers one call. Its questions and answers are in services.go.

// ServiceConfig says how to reach the Python program. The operator supplies
// the private home and, for memory lookups, the authority host file.
type ServiceConfig struct {
	Program   string `json:"program"`    // dsi-intelligence
	Git       string `json:"git"`        // the program that the service reads the clone with
	TimeoutMS int64  `json:"timeout_ms"` // of one call. It has to be longer than the time that a model gets
	Calls     int    `json:"calls"`      // at the same time
}

func executable(file string) bool {
	s, err := os.Stat(file)
	return err == nil && filepath.IsAbs(file) && filepath.Clean(file) == file && s.Mode().IsRegular() && s.Mode()&0o111 != 0
}

// check refuses a program that is not there and limits without sense.
func (c *ServiceConfig) check() error {
	switch {
	case !executable(c.Program):
		return wire.Fail(wire.Unavailable, "service_program_not_found", "program")
	case !executable(c.Git) || filepath.Base(c.Git) != "git":
		return wire.Fail(wire.Unavailable, "service_program_not_found", "git")
	case c.TimeoutMS < 1000 || c.TimeoutMS > 600_000:
		return wire.Fail(wire.Usage, "sources_not_valid", "service timeout_ms")
	case c.Calls < 1 || c.Calls > 16:
		return wire.Fail(wire.Usage, "sources_not_valid", "service calls")
	}
	return nil
}

// Connect returns a caller for the Python program of a configuration, or nil without one. One process answers one call. Go keeps the code
// index in the same private directory, so the service finds it there.
func (c *SourcesConfig) Connect(env wire.Env, clock func() int64, observe func(telemetry.Call)) (bridge.Caller, error) {
	if c.Service == nil {
		return nil, nil
	}
	home, err := wire.StateRoot(env)
	if err != nil {
		return nil, err
	}
	p := bridge.Process{Program: c.Service.Program, Args: []string{"serve"}, Timeout: time.Duration(c.Service.TimeoutMS) * time.Millisecond, Env: []string{
		"DSI_HOME=" + home, "HOME=" + home, "PATH=" + filepath.Dir(c.Service.Git), "LC_ALL=C.UTF-8", "PYTHONSAFEPATH=1", "PYTHONNOUSERSITE=1", "PYTHONDONTWRITEBYTECODE=1",
	}}
	if host := env(bridge.HostVariable); c.Memory != nil && host != "" {
		if !filepath.IsAbs(host) {
			return nil, wire.Fail(wire.Usage, "authority_host_not_valid", "path")
		}
		p.Env = append(p.Env, bridge.HostVariable+"="+host)
	}
	return telemetry.Observe(p, c.Service.Calls, clock, observe), nil
}
