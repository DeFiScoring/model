package index

import (
	"iter"
	"regexp"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

// This is a small SQL reader: what a migration does to tables, and which tables a query touches. It splits a text into
// tokens, so a keyword inside a string or a comment is never read as SQL. It does not execute SQL.

// hole stands for a part of a query that is known at run time only.
const hole = "\uFFFC"

type tokenKind uint8

const (
	wordToken tokenKind = iota
	nameToken           // quoted
	otherToken
	holeToken
	punctToken
)

type token struct {
	kind       tokenKind
	text       string
	key        string // the upper-case word or the sign, "" for the other kinds
	start, end int
}

func isWord(r rune) bool {
	// The old reader looked at UTF-16 units, so a letter above U+FFFF was a sign.
	return r == '_' || r == '$' || r <= 0xffff && (unicode.IsLetter(r) || unicode.IsNumber(r))
}

// closeQuote is the offset just after a quoted run that opens at i. A doubled closing quote stays inside, except in brackets.
func closeQuote(sql string, i int) int {
	q := sql[i]
	if q == '[' {
		q = ']'
	}
	for k := i + 1; k < len(sql); k++ {
		if sql[k] != q {
			continue
		}
		if q == ']' || k+1 == len(sql) || sql[k+1] != q {
			return k + 1
		}
		k++
	}
	return len(sql)
}

func tokenize(sql string) []token {
	var out []token
	for i := 0; i < len(sql); {
		r, n := utf8.DecodeRuneInString(sql[i:])
		take := func(kind tokenKind, end int, text, key string) {
			out = append(out, token{kind, text, key, i, end})
			i = end
		}
		switch rest := sql[i:]; {
		case isSpace(r):
			i += n
		case strings.HasPrefix(rest, "--"):
			if nl := strings.IndexByte(rest, '\n'); nl >= 0 {
				i += nl
			} else {
				i = len(sql)
			}
		case strings.HasPrefix(rest, "/*"):
			if end := strings.Index(rest[2:], "*/"); end >= 0 {
				i += end + 4
			} else {
				i = len(sql)
			}
		case strings.HasPrefix(rest, hole):
			take(holeToken, i+len(hole), "", "")
		case r == '\'' || r == '"' || r == '`' || r == '[':
			end := closeQuote(sql, i)
			body := sql[i+1 : end]
			if closer := sql[i]; end > i+1 && (sql[end-1] == closer && closer != '[' || closer == '[' && sql[end-1] == ']') {
				body = sql[i+1 : end-1]
			}
			switch {
			case r == '\'':
				take(otherToken, end, body, "")
			case strings.Contains(body, hole):
				take(holeToken, end, "", "")
			default:
				take(nameToken, end, body, "")
			}
		case isWord(r):
			end := i + n
			for end < len(sql) {
				x, m := utf8.DecodeRuneInString(sql[end:])
				if !isWord(x) {
					break
				}
				end += m
			}
			if text := sql[i:end]; r >= '0' && r <= '9' {
				take(otherToken, end, text, "")
			} else {
				take(wordToken, end, text, upper(text))
			}
		default:
			if r > 0xffff {
				out = append(out, token{punctToken, "", "", i, i + n}) // two units in the old reader
			}
			take(punctToken, i+n, sql[i:i+n], sql[i:i+n])
		}
	}
	return out
}

// statement is one SQL statement. key and is accept any position.
type statement []token

func (st statement) key(i int) string {
	if i < 0 || i >= len(st) {
		return ""
	}
	return st[i].key
}

// past skips words when all of them follow at i.
func (st statement) past(i int, words ...string) int {
	for k, w := range words {
		if st.key(i+k) != w {
			return i
		}
	}
	return i + len(words)
}

// name reads [schema.]name at i and returns the place after it. ok is false for a hole and for anything that is no name.
func (st statement) name(i int) (name string, next int, ok bool) {
	if st.key(i+1) == "." {
		i += 2
	}
	if i < 0 || i >= len(st) || st[i].kind > nameToken {
		return "", 0, false
	}
	return lower(st[i].text), i + 1, true
}

// statements splits at semicolons. The body of a trigger has its own, so a trigger ends at the END that closes no CASE.
func statements(tokens []token) iter.Seq[statement] {
	return func(yield func(statement) bool) {
		all := statement(tokens)
		from, open := 0, -1 // open counts the CASE inside a trigger body
		for i := range all {
			u := all.key(i)
			switch {
			case open >= 0:
				switch u {
				case "CASE":
					open++
				case "END":
					open--
				}
			case u == "BEGIN" && i > from && all.key(from) == "CREATE" && slices.Contains([]string{"TRIGGER", "TEMP", "TEMPORARY"}, all.key(from+1)):
				open = 0
			case u == ";":
				if i > from && !yield(all[from:i]) {
					return
				}
				from = i + 1
			}
		}
		if from < len(all) {
			yield(all[from:])
		}
	}
}

// migrationFacts lists the schema changes in order.
func migrationFacts(sql string) []SchemaChange {
	facts := []SchemaChange{}
	for st := range statements(tokenize(sql)) {
		span := Span{Start: st[0].start, End: st[len(st)-1].end}
		add := func(op string, at int) *SchemaChange {
			c := SchemaChange{Op: "unreadable", Span: span}
			if name, _, ok := st.name(at); ok {
				c.Op, c.Table = op, &name
			}
			facts = append(facts, c)
			return &facts[len(facts)-1]
		}
		switch a, b := st.key(0), st.key(1); {
		case a == "CREATE":
			i := 1
			if slices.Contains([]string{"TEMP", "TEMPORARY", "UNIQUE", "VIRTUAL"}, st.key(i)) {
				i++
			}
			what := st.key(i)
			i = st.past(i+1, "IF", "NOT", "EXISTS")
			switch what {
			case "TABLE":
				add("create", i)
			case "VIEW":
				add("create-view", i)
			case "INDEX", "TRIGGER":
				at := i + 1
				for at < len(st) && st.key(at) != "ON" {
					at++
				}
				add(strings.ToLower(what), min(at+1, len(st)))
			}
		case a == "DROP" && (b == "TABLE" || b == "VIEW"):
			add("drop", st.past(2, "IF", "EXISTS"))
		case a == "ALTER" && b == "TABLE":
			if _, next, ok := st.name(2); ok && st.key(next) == "RENAME" && st.key(next+1) == "TO" {
				c := add("rename", 2)
				if to, _, ok := st.name(next + 2); ok {
					c.To = &to
				}
			} else {
				add("alter", 2)
			}
		default:
			for _, q := range queryStatement(st) {
				facts = append(facts, SchemaChange{Op: q.Mode, Table: &q.Table, Span: span})
			}
		}
	}
	return facts
}

var notTables = map[string]bool{"select": true, "values": true, "unnest": true, "json_each": true, "json_tree": true, "pragma_table_info": true, "generate_series": true}

// systemTable is a table that the engine or the migration tool provides. No migration defines it.
var systemTable = regexp.MustCompile(`^(?:sqlite_\w+|dbstat|d1_migrations|_cf_\w+)$`)

// afterTable are words that can follow a table name and are no alias.
var afterTable = func() map[string]bool {
	m := map[string]bool{}
	for _, w := range strings.Fields("WHERE JOIN LEFT RIGHT INNER CROSS FULL NATURAL ON USING GROUP ORDER LIMIT HAVING UNION EXCEPT INTERSECT WINDOW INDEXED NOT") {
		m[w] = true
	}
	return m
}()

func queryStatement(st statement) []TableUse {
	found := []TableUse{}
	ctes := map[string]bool{}
	for i := range st {
		if st.key(i+1) == "AS" && st.key(i+2) == "(" && slices.Contains([]string{"WITH", ",", "RECURSIVE"}, st.key(i-1)) && st[i].kind <= nameToken {
			ctes[lower(st[i].text)] = true
		}
	}
	add := func(i int, mode string) int {
		name, next, ok := st.name(i)
		if !ok {
			return i + 1
		}
		if ctes[name] || notTables[name] || systemTable.MatchString(name) || st.key(next) == "(" && mode == "read" {
			return next
		}
		if use := (TableUse{mode, name}); !slices.Contains(found, use) {
			found = append(found, use)
		}
		return next
	}
	for i := range st {
		switch u := st.key(i); {
		case u == "FROM" && st.key(i-2) != "EXTRACT":
			if st.key(i-1) == "DELETE" {
				add(i+1, "write")
				continue
			}
			// FROM a, b AS c, d
			for k := add(i+1, "read"); k < len(st); k = add(k+1, "read") {
				if st.key(k) == "AS" {
					k++
				}
				if k < len(st) && st[k].kind == wordToken && (!isASCII(st[k].text) || !afterTable[st[k].key]) {
					k++
				}
				if st.key(k) != "," {
					break
				}
			}
		case u == "JOIN":
			add(i+1, "read")
		case u == "INTO":
			add(i+1, "write")
		case u == "UPDATE" && st.key(i-1) != "DO" && st.key(i+1) != "SET":
			add(st.past(i+1, "OR", st.key(i+2)), "write")
		}
	}
	return found
}

// foldWord finds an ASCII word in any case, with no letter, digit or "_" beside it, from a place on. It is -1 when there is none.
func foldWord(s, word string, from int) int {
	for i := from; i+len(word) <= len(s); i++ {
		if s[i]|0x20 == word[0]|0x20 && isASCII(s[i:i+len(word)]) && strings.EqualFold(s[i:i+len(word)], word) &&
			(i == 0 || !isWordByte(s[i-1])) && (i+len(word) == len(s) || !isWordByte(s[i+len(word)])) {
			return i
		}
	}
	return -1
}

func trimSpace(s string) string { return strings.TrimLeftFunc(s, isSpace) }

// looksLikeSQL finds what these expressions find together, and a test compares both:
//
//	/^\s*(?:--[^\n]*\n\s*)*(?:SELECT|INSERT|UPDATE|DELETE|WITH|REPLACE)\b/i
//	/\bSELECT\b[\s\S]*\bFROM\b|\b(?:INSERT|REPLACE)\b[\s\S]*\bINTO\b|\bUPDATE\b[\s\S]*\bSET\b|\bDELETE\s+FROM\b/i
//	and not /^\s*[A-Z][a-z]/
//
// SQL is written SELECT or select. "Select one from the list" is prose.
func looksLikeSQL(text string) bool {
	s := trimSpace(text)
	if len(s) > 1 && s[0] >= 'A' && s[0] <= 'Z' && s[1] >= 'a' && s[1] <= 'z' {
		return false
	}
	for strings.HasPrefix(s, "--") {
		nl := strings.IndexByte(s, '\n')
		if nl < 0 {
			return false
		}
		s = trimSpace(s[nl+1:])
	}
	n := 0
	for n < len(s) && isWordByte(s[n]) {
		n++
	}
	if n < 4 || n > 7 || !slices.Contains([]string{"SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "REPLACE"}, strings.ToUpper(s[:n])) {
		return false
	}
	for _, p := range [][2]string{{"SELECT", "FROM"}, {"INSERT", "INTO"}, {"REPLACE", "INTO"}, {"UPDATE", "SET"}} {
		if i := foldWord(text, p[0], 0); i >= 0 && foldWord(text, p[1], i+len(p[0])) >= 0 {
			return true
		}
	}
	for i := foldWord(text, "DELETE", 0); i >= 0; i = foldWord(text, "DELETE", i+1) {
		rest := text[i+len("DELETE"):]
		if next := trimSpace(rest); len(next) < len(rest) && foldWord(next, "FROM", 0) == 0 {
			return true
		}
	}
	return false
}

// queryTables lists the tables of a query text, where hole stands for each substitution. It is nil when the text is not SQL.
func queryTables(text string) *Query {
	if !looksLikeSQL(text) {
		return nil
	}
	q := &Query{Tables: []TableUse{}}
	for st := range statements(tokenize(text)) {
		for _, t := range queryStatement(st) {
			if !slices.Contains(q.Tables, t) {
				q.Tables = append(q.Tables, t)
			}
		}
		for i, t := range st {
			if t.kind == holeToken && slices.Contains([]string{"FROM", "JOIN", "INTO", "UPDATE"}, st.key(i-1)) {
				q.ComputedTable = true
			}
		}
	}
	return q
}
