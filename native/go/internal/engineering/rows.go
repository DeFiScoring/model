package engineering

import (
	"context"
	"database/sql/driver"
	"fmt"
	"io"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/mattn/go-sqlite3"

	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The states of a RowsResult.
const (
	RowsPassed = "passed"
	RowsFailed = "failed"
	RowsNotRun = "not_run"
)

// The levels of a finding: a refusal fails the patch, and a question goes to the reviewers.
const (
	Refuse = "refuse"
	Ask    = "question"
)

// RowsFinding is one observation of the run on rows.
type RowsFinding struct {
	Level string `json:"level"`
	Text  string `json:"text"`
}

// RowsResult is the result of a new migration on tables with made-up rows.
type RowsResult struct {
	Status   string        `json:"status"`
	Findings []RowsFinding `json:"findings"`
}

// RowsTimeout bounds one run on rows.
const RowsTimeout = 10 * time.Second

var (
	unsafeRE     = regexp.MustCompile(`(?i)\b(?:ATTACH|DETACH|PRAGMA|VACUUM|LOAD_EXTENSION|RECURSIVE|RANDOMBLOB|ZEROBLOB)\b`)
	deleteRE     = regexp.MustCompile(`^(?:WITH\b.*\b)?DELETE\b`)
	triggerRE    = regexp.MustCompile(`^CREATE (?:TEMP(?:ORARY)? )?TRIGGER\b`)
	copyRE       = regexp.MustCompile(`^(?:INSERT|REPLACE|UPDATE|CREATE TABLE|WITH)\b`)
	selectiveRE  = regexp.MustCompile(`\b(?:WHERE|LIMIT|OFFSET|DISTINCT|GROUP|HAVING|JOIN|UNION|EXCEPT|INTERSECT|OR (?:IGNORE|REPLACE))\b|^REPLACE`)
	valuesRE     = regexp.MustCompile(`\bVALUES\s*\(`)
	calculatedRE = regexp.MustCompile(`\bSELECT\b[^;]*\b\w+\s*\(|\bSELECT\b[^;]*(?:\|\||[-+/%])`)
	intRE        = regexp.MustCompile(`(?i)INT`)
	realRE       = regexp.MustCompile(`(?i)REAL|FLOA|DOUB|NUM|DEC`)
	blobRE       = regexp.MustCompile(`(?i)BLOB`)
	listedRE     = regexp.MustCompile(`'((?:[^']|'')*)'|(-?\d+(?:\.\d+)?)`)
)

func quoted(s string) string { return `"` + strings.ReplaceAll(s, `"`, `""`) + `"` }

// madeUp gives numbers with gaps, so that a copy with new row numbers is noticed.
func madeUp(kind string, i int) driver.Value {
	switch {
	case intRE.MatchString(kind):
		return float64((i + 1) * 7)
	case realRE.MatchString(kind):
		return float64(i) + 1.5
	case blobRE.MatchString(kind):
		return []byte{byte(i)}
	}
	return "Text " + strconv.Itoa(i)
}

// strictNames writes "name" as `name`. SQLite would take an unknown "name" for a text, which hides a typing error in a migration.
func strictNames(sql string) string {
	return sqlTokenRE.ReplaceAllStringFunc(sql, func(m string) string {
		if m[0] != '"' {
			return m
		}
		return "`" + strings.ReplaceAll(strings.ReplaceAll(m[1:len(m)-1], `""`, `"`), "`", "``") + "`"
	})
}

// MigrationOnRows applies the new migration of a patch to tables with rows, in memory and with a time limit. This is also the only way
// for a migration that is not purely additive to pass: every table with rows must keep its rows, its old values, its links and its rules.
// A statement that never ends leaves a question.
func MigrationOnRows(ctx context.Context, tree repair.Tree, patch repair.Patch, timeout time.Duration) RowsResult {
	var old, mine, names []string
	for p := range tree.Files {
		if migrationRE.MatchString(p) {
			names = append(names, p)
		}
	}
	slices.SortFunc(names, wire.Compare)
	for _, p := range names {
		old = append(old, tree.Files[p])
	}
	for _, f := range patch.Files {
		if migrationRE.MatchString(f.Path) {
			mine = append(mine, f.After)
		}
	}
	if len(mine) == 0 {
		return RowsResult{RowsPassed, []RowsFinding{}}
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	r, err := checkOnRows(ctx, old, mine)
	if err != nil || ctx.Err() != nil {
		return notRun("The migration did not finish on tables with rows.")
	}
	return r
}

func notRun(text string) RowsResult { return RowsResult{RowsNotRun, []RowsFinding{{Ask, text}}} }
func refused(text string) RowsResult {
	return RowsResult{RowsFailed, []RowsFinding{{Refuse, text}}}
}

type column struct {
	name, kind string
	notNull    bool
	dflt       driver.Value
	pk         bool
}

type table struct {
	name    string
	columns []column
	sql     string
	links   map[string]bool
	plain   bool // without rows, because made-up values do not fit
	rules   []string
	count   int64
	values  string
	refused []string
}

// rowsDB is one database in memory. The first error stays, and every later step does nothing.
type rowsDB struct {
	ctx    context.Context
	conn   *sqlite3.SQLiteConn
	denied bool
}

func openRows(ctx context.Context) (*rowsDB, error) {
	c, err := (&sqlite3.SQLiteDriver{}).Open(":memory:")
	if err != nil {
		return nil, err
	}
	d := &rowsDB{ctx: ctx, conn: c.(*sqlite3.SQLiteConn)}
	// It runs in this process, so a migration must not take the memory of the process or stay long in one step that cannot be stopped.
	d.conn.SetLimit(sqlite3.SQLITE_LIMIT_LENGTH, 4_000_000)
	d.conn.SetLimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 1000)
	for _, s := range []string{"PRAGMA max_page_count = 20000", "PRAGMA temp.max_page_count = 20000", "PRAGMA temp_store = MEMORY", "PRAGMA foreign_keys = ON"} {
		if err := d.exec(s); err != nil {
			_ = d.conn.Close()
			return nil, err
		}
	}
	return d, nil
}

func (d *rowsDB) exec(sql string, args ...driver.Value) error {
	_, err := d.conn.ExecContext(d.ctx, sql, named(args))
	return err
}

func named(args []driver.Value) []driver.NamedValue {
	out := make([]driver.NamedValue, len(args))
	for i, a := range args {
		out[i] = driver.NamedValue{Ordinal: i + 1, Value: a}
	}
	return out
}

// foreign runs a statement of a migration. The database itself refuses everything that reaches outside of it.
func (d *rowsDB) foreign(sql string) error {
	d.conn.RegisterAuthorizer(func(action int, a, b, _ string) int {
		const recursive = 33 // SQLITE_RECURSIVE
		switch action {
		case sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, recursive:
		case sqlite3.SQLITE_PRAGMA:
			// ALTER TABLE asks this one itself.
			if strings.EqualFold(a, "quick_check") {
				return sqlite3.SQLITE_OK
			}
		case sqlite3.SQLITE_FUNCTION:
			if name := strings.ToLower(b); name != "load_extension" && name != "randomblob" && name != "zeroblob" {
				return sqlite3.SQLITE_OK
			}
		default:
			return sqlite3.SQLITE_OK
		}
		d.denied = true
		return sqlite3.SQLITE_DENY
	})
	defer d.conn.RegisterAuthorizer(nil)
	return d.exec(strictNames(sql))
}

func (d *rowsDB) query(sql string, args ...driver.Value) ([][]driver.Value, error) {
	rows, err := d.conn.QueryContext(d.ctx, sql, named(args))
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	var out [][]driver.Value
	for {
		row := make([]driver.Value, len(rows.Columns()))
		if err := rows.Next(row); err == io.EOF {
			return out, nil
		} else if err != nil {
			return nil, err
		}
		for i, v := range row {
			if b, ok := v.([]byte); ok {
				row[i] = slices.Clone(b)
			}
		}
		out = append(out, row)
	}
}

func text(v driver.Value) string {
	switch x := v.(type) {
	case string:
		return x
	case []byte:
		return string(x)
	case nil:
		return ""
	}
	return fmt.Sprint(v)
}

func integer(v driver.Value) int64 { n, _ := v.(int64); return n }

func (d *rowsDB) number(sql string) (int64, error) {
	rows, err := d.query(sql)
	if err != nil || len(rows) != 1 {
		return 0, wire.Fail(wire.Failed, "query_failed")
	}
	return integer(rows[0][0]), nil
}

func (d *rowsDB) columns(name string) ([]column, error) {
	rows, err := d.query("PRAGMA table_info(" + quoted(name) + ")")
	out := []column{}
	for _, r := range rows {
		out = append(out, column{text(r[1]), text(r[2]), integer(r[3]) != 0, r[4], integer(r[5]) != 0})
	}
	return out, err
}

func (d *rowsDB) objects() ([]string, error) {
	rows, err := d.query("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")
	out := []string{}
	for _, r := range rows {
		out = append(out, text(r[0])+" "+text(r[1]))
	}
	return out, err
}

// rules are what the schema itself states. A row can satisfy a rule that is gone.
func (d *rowsDB) rules(name string) ([]string, error) {
	columns, err := d.columns(name)
	if err != nil {
		return nil, err
	}
	out := []string{}
	for _, c := range columns {
		if c.notNull {
			out = append(out, "NOT NULL of "+c.name)
		}
		if c.dflt != nil {
			out = append(out, "the default "+text(c.dflt)+" of "+c.name)
		}
		if c.pk {
			out = append(out, "the primary key "+c.name)
		}
	}
	links, err := d.query("PRAGMA foreign_key_list(" + quoted(name) + ")")
	if err != nil {
		return nil, err
	}
	for _, l := range links { // id, seq, table, from, to, on_update, on_delete, match
		out = append(out, fmt.Sprintf("the link from %s to %s (on delete %s)", text(l[3]), text(l[2]), strings.ToLower(text(l[6]))))
	}
	indexes, err := d.query("PRAGMA index_list(" + quoted(name) + ")")
	if err != nil {
		return nil, err
	}
	for _, x := range indexes { // seq, name, unique, origin, partial
		parts, err := d.query("PRAGMA index_info(" + quoted(text(x[1])) + ")")
		if err != nil {
			return nil, err
		}
		names := []string{}
		for _, p := range parts {
			if p[2] == nil {
				names = append(names, "an expression")
			} else {
				names = append(names, text(p[2]))
			}
		}
		kind := "the index"
		if integer(x[2]) != 0 {
			kind = "the unique rule"
		}
		out = append(out, kind+" on "+strings.Join(names, ", "))
	}
	return out, nil
}

// state is the number of rows and every value of the old columns. A whole number with a fraction of zero equals the integer.
func (d *rowsDB) state(t *table) (int64, string, error) {
	n, err := d.number("SELECT count(*) FROM " + quoted(t.name))
	if err != nil {
		return 0, "", err
	}
	list := []string{}
	for _, c := range t.columns {
		// The plus sign hides the declared type, so the driver returns the value as it is stored.
		list = append(list, "+`"+strings.ReplaceAll(c.name, "`", "``")+"`")
	}
	rows, err := d.query("SELECT " + strings.Join(list, ", ") + " FROM " + quoted(t.name) + " ORDER BY rowid")
	if err != nil {
		return 0, "", err
	}
	var b strings.Builder
	for _, r := range rows {
		for _, v := range r {
			if f, ok := v.(float64); ok && f == math.Trunc(f) && math.Abs(f) < 1<<53 {
				v = int64(f)
			}
			fmt.Fprintf(&b, "%T %q\n", v, fmt.Sprint(v))
		}
		b.WriteByte('\n')
	}
	return n, b.String(), nil
}

// fit is a value that a rule such as status IN ('open', 'done') allows, or a made-up one.
func (t *table) fit(c column, i int) driver.Value {
	re := regexp.MustCompile(`(?i)\b` + regexp.QuoteMeta(c.name) + "[\"`]?\\s+IN\\s*\\(([^)]*)\\)")
	if m := re.FindStringSubmatch(t.sql); m != nil {
		var l []driver.Value
		for _, x := range listedRE.FindAllStringSubmatch(m[1], -1) {
			if x[2] != "" {
				f, _ := strconv.ParseFloat(x[2], 64)
				l = append(l, f)
			} else {
				l = append(l, strings.ReplaceAll(x[1], "''", "'"))
			}
		}
		if len(l) > 0 {
			return l[i%len(l)]
		}
	}
	return madeUp(c.kind, i)
}

// row is fit for the first rows, and the first value again for a link of a later row, so that the link finds its row.
func (t *table) row(c column, i int) driver.Value {
	if i > 1 && t.links[c.name] {
		return t.fit(c, 0)
	}
	return t.fit(c, i)
}

func (d *rowsDB) insert(name string, columns []column, value func(column) driver.Value) error {
	if len(columns) == 0 {
		return d.exec("INSERT INTO " + quoted(name) + " DEFAULT VALUES")
	}
	names, marks, values := []string{}, []string{}, []driver.Value{}
	for _, c := range columns {
		names, marks, values = append(names, "`"+strings.ReplaceAll(c.name, "`", "``")+"`"), append(marks, "?"), append(values, value(c))
	}
	return d.exec("INSERT INTO "+quoted(name)+" ("+strings.Join(names, ", ")+") VALUES ("+strings.Join(marks, ", ")+")", values...)
}

// small writes a row with nothing that may be empty, as old code does.
func (d *rowsDB) small(t *table, i int) error {
	least := []column{}
	for _, c := range t.columns {
		if c.notNull && c.dflt == nil && (!c.pk || !intRE.MatchString(c.kind)) {
			least = append(least, c)
		}
	}
	return d.insert(t.name, least, func(c column) driver.Value { return t.row(c, i) })
}

// refuses lists odd values that a rule of a column refuses. The same value must still be refused afterwards.
func (d *rowsDB) refuses(t *table) ([]string, error) {
	out := []string{}
	if t.plain {
		return out, nil
	}
	for _, c := range t.columns {
		if intRE.MatchString(c.kind) && c.pk {
			continue
		}
		for _, odd := range []driver.Value{"\u0001 odd", float64(-999_999_937)} {
			if err := d.exec("SAVEPOINT odd"); err != nil {
				return nil, err
			}
			err := d.insert(t.name, t.columns, func(x column) driver.Value {
				if x.name == c.name {
					return odd
				}
				return t.row(x, 9)
			})
			if err != nil {
				label, ok := odd.(string)
				if !ok {
					label = "-999999937"
				}
				out = append(out, c.name+" "+label)
			}
			if err := d.exec("ROLLBACK TO odd; RELEASE odd"); err != nil {
				return nil, err
			}
		}
	}
	return out, nil
}

// alike asks about statements that made-up rows cannot judge.
func alike(statements []string) []RowsFinding {
	out := []RowsFinding{}
	for _, s := range statements {
		if safeStatement(s) {
			continue
		}
		switch {
		case triggerRE.MatchString(s):
			out = append(out, RowsFinding{Ask, "The migration adds a trigger, which changes rows later. What does it change?"})
		case copyRE.MatchString(s) && selectiveRE.MatchString(s):
			out = append(out, RowsFinding{Ask, "This statement does not treat all rows alike: " + cut(s, 200) + ". Are rows or values lost on real data?"})
		case calculatedRE.MatchString(valuesRE.ReplaceAllString(s, "VALUES ")):
			out = append(out, RowsFinding{Ask, "This statement copies calculated values: " + cut(s, 200) + ". Does each old value survive?"})
		}
	}
	return out
}

func checkOnRows(ctx context.Context, old, mine []string) (RowsResult, error) {
	const notRunnable = "A migration has a statement that this check does not run."
	if slices.ContainsFunc(slices.Concat(old, mine), unsafeRE.MatchString) {
		return notRun(notRunnable), nil
	}
	var said []string
	for _, s := range mine {
		said = append(said, statements(plainSQL(s))...)
	}
	risky := slices.ContainsFunc(said, func(s string) bool { return !safeStatement(s) })
	if slices.ContainsFunc(said, deleteRE.MatchString) {
		return refused("The migration deletes rows."), nil
	}
	d, err := openRows(ctx)
	if err != nil {
		return RowsResult{}, err
	}
	defer func() { _ = d.conn.Close() }()
	findings := alike(said)
	ask := func(format string, args ...any) {
		findings = append(findings, RowsFinding{Ask, fmt.Sprintf(format, args...)})
	}
	for _, s := range old {
		if err := d.foreign(s); err != nil {
			return notRun("The earlier migrations do not run in SQLite alone."), nil
		}
	}
	if err := d.exec("PRAGMA foreign_keys = OFF; PRAGMA ignore_check_constraints = OFF;"); err != nil {
		return RowsResult{}, err
	}
	before, err := d.objects()
	if err != nil {
		return RowsResult{}, err
	}
	var tables []*table
	for _, x := range before {
		name, isTable := strings.CutPrefix(x, "table ")
		if !isTable {
			continue
		}
		t, err := d.fill(name)
		if err != nil {
			return RowsResult{}, err
		}
		if t.plain {
			if risky {
				return notRun("The migration is not additive, and made-up values do not fit the rules of `" + name + "`, so it was not checked on rows."), nil
			}
			ask("The table `%s` was checked without rows, because made-up values do not fit its rules.", name)
		}
		tables = append(tables, t)
	}
	for _, t := range tables {
		if t.rules, err = d.rules(t.name); err != nil {
			return RowsResult{}, err
		}
	}
	for _, t := range tables {
		if t.count, t.values, err = d.state(t); err == nil {
			t.refused, err = d.refuses(t)
		}
		if err != nil {
			return notRun("A table without a row number was not checked."), nil
		}
	}
	// D1 enforces foreign keys, so dropping a table also deletes the rows that hang on it.
	loose, err := d.broken()
	if err == nil {
		err = d.exec("PRAGMA foreign_keys = ON")
	}
	if err != nil {
		return RowsResult{}, err
	}
	for _, s := range mine {
		if err := d.foreign(s); err != nil {
			if d.denied {
				return notRun(notRunnable), nil
			}
			return refused("The migration fails on a database that has rows."), nil
		}
	}
	now, err := d.broken()
	if err != nil {
		return RowsResult{}, err
	}
	if now > loose {
		return refused("Rows point to rows that are gone."), nil
	}
	if err := d.exec("PRAGMA foreign_keys = OFF"); err != nil {
		return RowsResult{}, err
	}
	have, err := d.objects()
	if err != nil {
		return RowsResult{}, err
	}
	if gone := slices.DeleteFunc(slices.Clone(before), func(x string) bool { return slices.Contains(have, x) }); len(gone) > 0 {
		return refused("The migration removes " + strings.Join(gone, ", ") + "."), nil
	}
	for _, t := range tables {
		bad, err := d.compare(t, risky, ask)
		if err != nil {
			return RowsResult{}, err
		}
		if bad != "" {
			return refused(bad), nil
		}
	}
	for _, t := range tables {
		if t.plain {
			continue
		}
		columns, err := d.columns(t.name)
		if err != nil {
			return RowsResult{}, err
		}
		for _, c := range columns {
			if slices.ContainsFunc(t.columns, func(x column) bool { return x.name == c.name }) {
				continue
			}
			n, err := d.number("SELECT count(*) FROM " + quoted(t.name) + " WHERE " + quoted(c.name) + " IS NULL")
			if err != nil {
				return RowsResult{}, err
			}
			if n >= 3 {
				ask("Rows that already exist in `%s` have no value in the new column `%s`. Is that meant?", t.name, c.name)
			}
		}
	}
	return RowsResult{RowsPassed, findings}, nil
}

func (d *rowsDB) broken() (int, error) {
	rows, err := d.query("PRAGMA foreign_key_check")
	return len(rows), err
}

// fill writes three rows: two with every value, and one with nothing that may be empty.
func (d *rowsDB) fill(name string) (*table, error) {
	t := &table{name: name, links: map[string]bool{}}
	var err error
	if t.columns, err = d.columns(name); err != nil {
		return nil, err
	}
	rows, err := d.query("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", name)
	if err != nil {
		return nil, err
	}
	if len(rows) == 1 {
		t.sql = text(rows[0][0])
	}
	links, err := d.query("PRAGMA foreign_key_list(" + quoted(name) + ")")
	if err != nil {
		return nil, err
	}
	for _, l := range links {
		t.links[text(l[3])] = true
	}
	for i := range 2 {
		if err == nil {
			err = d.insert(name, t.columns, func(c column) driver.Value { return t.fit(c, i) })
		}
	}
	if err == nil {
		err = d.small(t, 2)
	}
	if err != nil {
		t.plain = true
		return t, d.exec("DELETE FROM " + quoted(name))
	}
	return t, nil
}

// compare looks at one old table after the migration. It returns why the migration is refused, or "".
func (d *rowsDB) compare(t *table, risky bool, ask func(string, ...any)) (string, error) {
	count, values, err := d.state(t)
	if err != nil {
		return "A column of `" + t.name + "` is gone.", nil
	}
	if count != t.count {
		return "Rows of `" + t.name + "` are lost or repeated.", nil
	}
	if values != t.values && risky {
		return "The migration changes values in old columns of `" + t.name + "`.", nil
	}
	has, err := d.rules(t.name)
	if err != nil {
		return "", err
	}
	if lost := slices.DeleteFunc(slices.Clone(t.rules), func(x string) bool { return slices.Contains(has, x) }); len(lost) > 0 {
		ask("`%s` loses %s. Is that meant?", t.name, strings.Join(some(lost, 5), ", "))
	}
	for _, x := range has {
		names, unique := strings.CutPrefix(x, "the unique rule on ")
		if !unique || slices.Contains(t.rules, x) || slices.ContainsFunc(strings.Split(names, ", "), func(c string) bool {
			return !slices.ContainsFunc(t.columns, func(o column) bool { return o.name == c })
		}) {
			continue
		}
		ask("T%s is new for `%s`. Two old rows with equal values would stop the migration. Has that been checked on real data?", x[1:], t.name)
		break
	}
	after, err := d.refuses(t)
	if err != nil {
		return "", err
	}
	for _, x := range t.refused {
		if !slices.Contains(after, x) {
			name, _, _ := strings.Cut(x, " ")
			return "`" + t.name + "` now accepts values for `" + name + "` that it refused before.", nil
		}
	}
	if values != t.values {
		ask("The migration changes values in old columns of `%s`. Is that meant?", t.name)
	}
	// Old code still runs while the migration is applied, and again after a rollback.
	if !t.plain && d.small(t, 3) != nil {
		return "Code that does not know the new schema cannot write to `" + t.name + "` any more.", nil
	}
	return "", nil
}
