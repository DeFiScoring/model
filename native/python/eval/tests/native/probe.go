// Asks two parts of the Go program that no public command shows: the facts of planning, and what a writer gets.
//
// tests/native/programs.py builds this file as a command of native/go with `go build -overlay`, so nothing is written there.
// It speaks version 1 of the process protocol.
package main

import (
	"context"
	"os"
	"path/filepath"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type question struct {
	Clone    string  `json:"clone"`
	Name     string  `json:"name"`
	Revision string  `json:"revision"`
	Index    *string `json:"index"` // a file that `index build` stored, or null
}

func asked(ask func(context.Context, question) (any, error)) bridge.Handler {
	return func(ctx context.Context, input any) (any, error) {
		var q question
		b, err := wire.Canonical(input)
		if err != nil || wire.Decode(b, &q) != nil {
			return nil, wire.Fail(wire.Usage, "invalid_question")
		}
		return ask(ctx, q)
	}
}

func planningFacts(ctx context.Context, q question) (any, error) {
	o := planning.ReadOptions{Clone: q.Clone, Repo: q.Name, Rev: q.Revision}
	if q.Index != nil {
		var err error
		if o.Index, err = planning.ReadIndex(*q.Index); err != nil {
			return nil, err
		}
	}
	f, err := planning.ReadRepository(ctx, o)
	if err != nil {
		return nil, err
	}
	return f.Data, nil
}

// repairWriter runs the real workbench up to its writer, and returns everything that the writer gets. The authority is the stand-in of
// the Go tests. The request is the synthetic one of a family, and the dossier around it holds nothing of the repository.
func repairWriter(ctx context.Context, q question) (any, error) {
	dir, err := os.MkdirTemp("", "dsi-writer-")
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	defer func() { _ = os.RemoveAll(dir) }()
	const family = "node_service"
	request, err := engineering.NewRequest(evaluation.RequestOf(family, q.Revision, map[string]any{"good": q.Revision}))
	if err != nil {
		return nil, err
	}
	d := &engineering.Dossier{Schema: engineering.DossierSchema, Status: engineering.Ready, Repo: q.Name, BaseSHA: q.Revision, Request: request, Issue: &engineering.DossierIssue{Number: 1, Title: "Synthetic"}}
	ready := &engineering.Prepared{Dossier: d}
	if ready.Digest, err = wire.Digest(d); err != nil {
		return nil, err
	}
	now := func() int64 { return time.Now().UnixMilli() }
	actors := evaluation.Actors("typescript-cloudflare-engineer")
	writes := evaluation.NewWriteAuthority(actors.Writer.ID, now)
	var got *engineering.Assignment
	bench, err := engineering.OpenWorkbench(ctx, engineering.WorkbenchOptions{
		Dir: filepath.Join(dir, "work"), AnchorDir: filepath.Join(dir, "anchor"), Clone: q.Clone, Actors: actors, Clock: now, Authority: writes, Leases: writes,
		Runtime: struct{ engineering.Runtime }{}, // the writer below runs nothing
		Writer: func(_ context.Context, a engineering.Assignment) (*engineering.Made, error) {
			got = &a
			return nil, nil
		},
	})
	if err != nil {
		return nil, err
	}
	defer func() { _ = bench.Close() }()
	if err := bench.Save(ready); err != nil {
		return nil, err
	}
	task, err := engineering.TaskFor(ready, "wf.trial", wire.FormatUTC(now()), 1000)
	if err != nil {
		return nil, err
	}
	_, err = bench.Tools().Prepare(ctx, &operations.View{ID: "wf.trial", Proposal: operations.Proposal{Task: task, Repo: q.Name, BaseSHA: q.Revision, Author: operations.Actor{ID: actors.Writer.ID, Role: actors.Writer.Role, Kind: actors.Writer.Kind}}})
	if got == nil {
		if err == nil {
			err = wire.Fail(wire.Internal, "writer_not_asked")
		}
		return nil, err
	}
	return got, nil
}

func main() {
	err := bridge.Serve(context.Background(), os.Stdin, os.Stdout, map[string]bridge.Handler{"planning.facts": asked(planningFacts), "repair.writer": asked(repairWriter)})
	if err != nil {
		os.Exit(wire.ExitCode(err))
	}
}
