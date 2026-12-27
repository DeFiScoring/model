package orchestration

import (
	"context"
	"path/filepath"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command shows and cancels tasks. It has no authority service, so it accepts no approval and no review.
var Command = wire.Command{Name: "tasks", Summary: "Task state: tasks list|show ID|cancel ID --actor ID|profile WORK [--write]", Run: command}

type options struct {
	words []string
	actor *string
	write bool
}

func parseOptions(args []string) (o options, err error) {
	bad := wire.Fail(wire.Usage, "bad_option") // its text is not shown, because it can hold a key
	for i := 0; i < len(args); i++ {
		name, value, joined := strings.Cut(args[i], "=")
		switch {
		case args[i] == "--":
			o.words = append(o.words, args[i+1:]...)
			return o, nil
		case name == "--actor" && joined:
			o.actor = &value
		case name == "--actor":
			// A value that looks like an option is a forgotten value.
			if i++; i >= len(args) || len(args[i]) > 1 && args[i][0] == '-' {
				return o, bad
			}
			o.actor = &args[i]
		case args[i] == "--write":
			o.write = true
		case len(args[i]) > 1 && args[i][0] == '-':
			return o, bad
		default:
			o.words = append(o.words, args[i])
		}
	}
	return o, nil
}

func command(ctx context.Context, args []string, io wire.IO) (code int, err error) {
	o, err := parseOptions(args)
	if err != nil {
		return 0, err
	}
	words := append(o.words, "", "")
	action, id := words[0], words[1]
	switch action {
	case "list", "show", "cancel", "profile":
	default:
		return 0, wire.Fail(wire.Usage, "unknown_action", "list, show, cancel or profile")
	}
	if action != "list" && id == "" {
		return 0, wire.Fail(wire.Usage, "argument_required")
	}
	show := func(v any) (int, error) {
		b, err := wire.Pretty(v)
		if err == nil {
			_, err = io.Out.Write(b)
		}
		return 0, err
	}
	if action == "profile" {
		mode := ReadOnly
		if o.write {
			mode = Write
		}
		name, err := ProfileFor(id, mode)
		if err != nil {
			return 0, err
		}
		p := Profiles[name]
		return show(map[string]any{"profile": name, "work": p.Work, "may_write": p.MayWrite, "reviews": p.Reviews})
	}
	dir, err := wire.StoreDir("tasks", io.Env)
	if err != nil {
		return 0, err
	}
	anchor, err := AnchorFile("tasks", io.Env)
	if err != nil {
		return 0, err
	}
	s, err := Open(ctx, filepath.Join(dir, "tasks.sqlite"), Options{Anchor: anchor})
	if err != nil {
		return 0, err
	}
	defer func() {
		if e := s.Close(); err == nil {
			err = e
		}
	}()
	if action == "cancel" {
		if o.actor == nil {
			return 0, wire.Fail(wire.Usage, "actor_required")
		}
		t, err := s.Cancel(ctx, id, Actor{*o.actor, "human-owner", "human"}, SteadyClock(nil)())
		if err != nil {
			return 0, err
		}
		return show(t)
	}
	back, err := s.Rollback(ctx)
	if err != nil {
		return 0, err
	}
	if action == "list" {
		tasks, err := s.List(ctx)
		if err != nil {
			return 0, err
		}
		type line struct {
			ID      string  `json:"id"`
			State   string  `json:"state"`
			Profile string  `json:"profile"`
			Reason  *string `json:"reason"`
		}
		lines := []line{}
		for _, t := range tasks {
			lines = append(lines, line{t.ID, t.State, t.Profile, t.TerminalReason})
		}
		return show(map[string]any{"rolled_back": back, "tasks": lines})
	}
	t, err := s.Get(ctx, id)
	if err != nil {
		return 0, err
	}
	c, err := s.Candidate(ctx, id)
	if err != nil {
		return 0, err
	}
	reviews, err := s.Reviews(ctx, id)
	if err != nil {
		return 0, err
	}
	events, err := s.Events(ctx, id)
	if err != nil {
		return 0, err
	}
	var sealed *string
	if c != nil {
		sealed = &c.Digest
	}
	return show(map[string]any{"rolled_back": back, "task": t, "candidate": sealed, "reviews": reviews, "events": events})
}
