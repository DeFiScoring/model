package operations

import (
	"context"
	"database/sql"
)

// Look gives tests what the executor sees at the service.
func (x *Executor) Look(workflow, key string, kind Kind, a Args) (r *Result, taken bool) {
	f := x.look(workflow, key, kind, a)
	return f.result, f.taken
}

// Holds gives tests one precondition.
func Holds(name string, v *View, f *Facts) bool { return holds(name, v, f) }

// Has tells whether a fact is given.
func (f *Facts) Has(name string) bool { return f.has(name) }

// Raw runs a statement on the connection of the ledger, as somebody with the file could.
func (l *Ledger) Raw(ctx context.Context, f func(*sql.Conn) error) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	return f(l.conn)
}
