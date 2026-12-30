package index

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	json "encoding/json/v2"
	"maps"
	"runtime"
	"slices"
	"strings"
	"sync"
	"sync/atomic"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Options selects what to build. Name is OWNER/REPOSITORY, which every citation carries. Policy nil is the built-in
// policy. Workers limits the parsers that run at one time, and 0 is one for each processor. It never changes the result.
type Options struct {
	Name, Rev string
	Policy    *Policy
	Workers   int
}

// batchBytes limits the source text that waits for a parser.
const batchBytes = 8 << 20

// digestOf is wire.Digest for the types of this package. They write canonical JSON themselves, so one pass is enough.
func digestOf(v any) (string, error) {
	h := sha256.New()
	if err := json.MarshalWrite(h, v); err != nil {
		return "", wire.Fail(wire.Internal, "index_not_canonical")
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

type collected struct {
	rules    *Rules
	files    Files
	excluded []Excluded
	facts    FactsByPath
	parsed   int
}

type goBlob struct {
	oid, role   string
	conditional bool
}

func reusableGo(previous *Built) map[goBlob]*Facts {
	if previous == nil {
		return nil
	}
	byBlob := map[goBlob]*Facts{}
	for path, facts := range previous.Facts {
		if facts != nil && facts.Go != nil {
			byBlob[goBlob{previous.Index.Files[path].Blob, facts.Role, goFilenameConditional(path)}] = facts
		}
	}
	return byBlob
}

// collect selects files, and then extracts facts from each blob that the previous index does not already cover.
func collect(ctx context.Context, repo gitread.Repo, commit string, rules *Rules, reuse *Built, workers int) (*collected, error) {
	tree, err := repo.ListTree(ctx, commit)
	if err != nil {
		return nil, err
	}
	c := &collected{rules: rules, files: Files{}, excluded: []Excluded{}, facts: FactsByPath{}}
	var fresh []parseJob
	oldGo := reusableGo(reuse)
	held := evalpath.Blobs(tree)
	for _, e := range tree {
		why := rules.Excluded(e)
		if why == "" && held[e.OID] {
			why = heldOut // evaluation material under another name
		}
		if why != "" {
			c.excluded = append(c.excluded, Excluded{e.Path, why})
			continue
		}
		f := File{Blob: e.OID, Bytes: e.Bytes, Language: OrNull(rules.Language(e.Path))}
		c.files[e.Path] = f
		if f.Language == "" {
			continue
		}
		if reuse != nil && reuse.Facts[e.Path] != nil && reuse.Index.Files[e.Path].Blob == e.OID {
			c.facts[e.Path] = reuse.Facts[e.Path]
			continue
		}
		if f.Language == "go" && oldGo != nil {
			if previous := oldGo[goBlob{e.OID, RoleOf(e.Path), goFilenameConditional(e.Path)}]; previous != nil {
				c.facts[e.Path] = previous
				continue
			}
		}
		fresh = append(fresh, parseJob{path: e.Path, language: string(f.Language), blob: e.OID, bytes: e.Bytes})
	}
	c.parsed = len(fresh)
	facts, err := parseAll(ctx, repo, fresh, workers)
	if err != nil {
		return nil, err
	}
	for i, j := range fresh {
		c.facts[j.path] = facts[i]
	}
	return c, nil
}

type parseJob struct {
	path, language, blob string
	bytes                int64
	data                 []byte
	at                   int
}

// parseAll reads the blobs in batches and parses them in a bounded pool. Every result has its own place, so the order of the work does not matter.
func parseAll(ctx context.Context, repo gitread.Repo, jobs []parseJob, workers int) ([]*Facts, error) {
	out := make([]*Facts, len(jobs))
	if workers <= 0 {
		workers = runtime.GOMAXPROCS(0)
	}
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	queue := make(chan parseJob)
	var failure atomic.Pointer[wire.Error]
	var pool sync.WaitGroup
	for range min(workers, len(jobs)) {
		pool.Go(func() {
			for j := range queue {
				f, err := extract(j)
				if err != nil {
					failure.CompareAndSwap(nil, err)
					cancel()
					return
				}
				out[j.at] = f
			}
		})
	}
	err := feed(ctx, repo, jobs, queue)
	close(queue)
	pool.Wait()
	if f := failure.Load(); f != nil {
		return nil, f
	}
	return out, err
}

// extract keeps a defect in the reader of one file from ending the whole process. The file is named, its text is not.
func extract(j parseJob) (f *Facts, err *wire.Error) {
	defer func() {
		if recover() != nil {
			err = wire.Fail(wire.Internal, "extractor_failed", j.path)
		}
	}()
	return ExtractFacts(j.path, j.language, j.data), nil
}

func feed(ctx context.Context, repo gitread.Repo, jobs []parseJob, queue chan<- parseJob) error {
	for from := 0; from < len(jobs); {
		to, size, oids := from, int64(0), []string{}
		for ; to < len(jobs) && (to == from || size+jobs[to].bytes <= batchBytes); to++ {
			size += jobs[to].bytes
			oids = append(oids, jobs[to].blob)
		}
		blobs, err := repo.ReadBlobs(ctx, oids)
		if err != nil {
			return err
		}
		for ; from < to; from++ {
			j := jobs[from]
			j.data, j.at = blobs[j.blob], from
			select {
			case queue <- j:
			case <-ctx.Done():
				return wire.Fail(wire.Unavailable, "cancelled")
			}
		}
	}
	return nil
}

var noFacts = &Facts{Role: "source"}

func assemble(name, commit string, c *collected) (*Built, error) {
	joined, reasons := make(FactsByPath, len(c.files)), map[string]string{}
	for path, f := range c.files {
		switch facts := c.facts[path]; {
		case f.Language == "":
			joined[path] = noFacts // it still exists, so an import or a mention can resolve to it
		case facts.Unreadable != "":
			c.excluded = append(c.excluded, Excluded{path, facts.Unreadable})
		default:
			joined[path] = facts
		}
	}
	slices.SortFunc(c.excluded, func(a, b Excluded) int { return wire.Compare(a.Path, b.Path) })
	for _, e := range c.excluded {
		reasons[e.Path] = e.Reason
	}
	graph, err := Link(joined, reasons)
	if err != nil {
		return nil, err
	}
	symbols := []SymbolAt{}
	for _, path := range sortedKeys(c.files) {
		f := c.files[path]
		facts := joined[path]
		if facts == nil || facts == noFacts {
			continue
		}
		f.Role, f.Module, f.Errors, f.Tests, f.UnresolvedMemberCalls = OrNull(facts.Role), facts.Module, facts.Errors, len(facts.Tests), facts.UnresolvedMemberCalls
		if facts.Go != nil {
			f.Go, f.Module = facts.Go, OrNull(graph.GoPaths[path])
		}
		f.MemberCalls = maps.Clone(facts.MemberCalls)
		for name, n := range graph.OnValues[path] {
			if f.MemberCalls == nil {
				f.MemberCalls = Counts{}
			}
			f.MemberCalls[name] += n
			f.UnresolvedMemberCalls += n
		}
		c.files[path] = f
		for _, s := range facts.Symbols {
			symbols = append(symbols, SymbolAt{Exported: s.Exported, Kind: s.Kind, Name: s.Name, Path: path, Span: s.Span})
		}
	}
	b := &Built{Facts: c.facts, Stats: Stats{Files: len(c.files), Parsed: c.parsed, Reused: len(c.facts) - c.parsed}}
	b.Index = &Index{
		Commit: commit, Edges: graph.Edges, Excluded: c.excluded, Extractor: Extractor, Files: c.files, PolicyDigest: c.rules.Digest(), Repo: name,
		Routes: graph.Routes, Schema: "dsi.code-index.v1", Symbols: symbols, Tables: graph.Tables, Unresolved: graph.Unresolved,
	}
	b.Digest, b.FactsDigest, err = b.digests()
	return b, err
}

// digests are the digests of the index and of the facts as they are now.
func (b *Built) digests() (index, facts string, err error) {
	var other error
	var wait sync.WaitGroup
	wait.Go(func() { facts, other = digestOf(b.Facts) })
	index, err = digestOf(b.Index)
	wait.Wait()
	if err == nil {
		err = other
	}
	return index, facts, err
}

// Build makes the whole index of a revision. Nothing in the revision is executed.
func Build(ctx context.Context, repo gitread.Repo, o Options) (*Built, error) {
	rules, err := o.Policy.Compile()
	if err != nil {
		return nil, err
	}
	commit, err := repo.ResolveCommit(ctx, o.Rev)
	if err != nil {
		return nil, err
	}
	c, err := collect(ctx, repo, commit, rules, nil, o.Workers)
	if err != nil {
		return nil, err
	}
	return assemble(o.Name, commit, c)
}

// Update moves an index to another revision. Only changed blobs are parsed again, and every edge is linked again from
// facts, so the result equals a full build. The name of the repository comes from the previous index.
func Update(ctx context.Context, previous *Built, repo gitread.Repo, o Options) (*Built, error) {
	rules, err := o.Policy.Compile()
	if err != nil {
		return nil, err
	}
	old := previous.Index
	if old.Extractor.Digest != Extractor.Digest || old.PolicyDigest != rules.Digest() {
		return nil, wire.Fail(wire.Drift, "index_not_reusable", "the extractor or policy changed, run a full build")
	}
	if index, facts, err := previous.digests(); err != nil || index != previous.Digest || facts != previous.FactsDigest {
		return nil, wire.Fail(wire.Drift, "index_corrupt")
	}
	commit, err := repo.ResolveCommit(ctx, o.Rev)
	if err != nil {
		return nil, err
	}
	c, err := collect(ctx, repo, commit, rules, previous, o.Workers)
	if err != nil {
		return nil, err
	}
	next, err := assemble(old.Repo, commit, c)
	if err != nil {
		return nil, err
	}
	next.Delta, err = compareIndexes(old, next.Index)
	return next, err
}

func compareIndexes(old, next *Index) (*Delta, error) {
	d := &Delta{From: old.Commit, To: next.Commit, Changed: []string{}, Removed: []string{}}
	for path, f := range old.Files {
		if g, ok := next.Files[path]; !ok {
			d.Changed, d.Removed = append(d.Changed, path), append(d.Removed, path)
		} else if f.Blob != g.Blob {
			d.Changed = append(d.Changed, path)
		}
	}
	for path := range next.Files {
		if _, ok := old.Files[path]; !ok {
			d.Changed = append(d.Changed, path)
		}
	}
	slices.SortFunc(d.Changed, wire.Compare)
	slices.SortFunc(d.Removed, wire.Compare)
	start := map[string]bool{}
	for _, p := range d.Changed {
		start[p] = true
	}
	for path, before := range old.Files {
		if after, ok := next.Files[path]; ok && before.Module != after.Module {
			start[path] = true // a manifest can change an untouched declaration's package identity
		}
	}
	relinked(old, next, start)
	var err error
	d.Invalidated, err = dependents(slices.Concat(old.Edges, next.Edges), sortedKeys(start))
	return d, err
}

// row is an edge or a gap as a value that can be compared.
type row struct {
	kind, basis, reason string
	from, to            nodeValue
	hasTarget           bool
	target, source      string
	count               int
	span                Span
}

type nodeValue struct {
	path, symbol, table, schema, match, method, route string
	hasSymbol, hasMethod                              bool
}

func (n Node) value() nodeValue {
	v := nodeValue{path: n.Path, symbol: Text(n.Symbol), hasSymbol: n.Symbol != nil, table: n.Table, schema: n.Schema}
	if n.Route != nil {
		v.match, v.method, v.hasMethod, v.route = n.Route.Match, Text(n.Route.Method), n.Route.Method != nil, n.Route.Path
	}
	return v
}

func (x *Index) rows(visit func(row, string)) {
	for i := range x.Edges {
		e := &x.Edges[i]
		visit(row{kind: e.Type, basis: e.Basis, from: e.From.value(), to: e.To.value(), source: e.Source, count: e.Count, span: e.Span}, e.Source)
	}
	for i := range x.Unresolved {
		g := &x.Unresolved[i]
		visit(row{kind: g.Type, reason: g.Reason, from: g.From.value(), hasTarget: g.Target != nil, target: Text(g.Target), count: g.Count, span: g.Span}, g.From.Path)
	}
}

// relinked adds the files whose own edges or gaps differ between two indexes. A new route or a removed script changes files that nobody edited.
func relinked(old, next *Index, files map[string]bool) {
	before := make(map[row]string, len(old.Edges)+len(old.Unresolved))
	old.rows(func(r row, file string) { before[r] = file })
	next.rows(func(r row, file string) {
		if _, ok := before[r]; ok {
			delete(before, r)
		} else {
			files[file] = true
		}
	})
	for _, file := range before {
		files[file] = true
	}
}

// dependents are the files that depend on any of the paths, through any edge. Tables and routes connect files too.
func dependents(edges []Edge, paths []string) ([]string, error) {
	back := map[string][]string{}
	add := func(to, from string) { back[to] = append(back[to], from) }
	for i := range edges {
		e := &edges[i]
		to := e.To.Path
		if to == "" {
			b, err := e.To.append([]byte{0}) // no path starts with this byte
			if err != nil {
				return nil, wire.Fail(wire.Internal, "index_not_canonical")
			}
			to = string(b)
		}
		switch e.Type {
		case "tested-by":
			add(e.From.Path, to)
		case "migrates", "implements-route":
			add(to, e.From.Path)
			add(e.From.Path, to)
		default:
			add(to, e.From.Path)
		}
	}
	seen, queue := map[string]bool{}, slices.Clone(paths)
	for _, p := range paths {
		seen[p] = true
	}
	for len(queue) > 0 {
		p := queue[len(queue)-1]
		queue = queue[:len(queue)-1]
		for _, d := range back[p] {
			if !seen[d] {
				seen[d] = true
				queue = append(queue, d)
			}
		}
	}
	out := []string{}
	for p := range seen {
		if !strings.HasPrefix(p, "\x00") {
			out = append(out, p)
		}
	}
	slices.SortFunc(out, wire.Compare)
	return out, nil
}
