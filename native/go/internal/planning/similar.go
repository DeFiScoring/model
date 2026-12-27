package planning

import (
	"cmp"
	"math"
	"slices"
	"strings"
	"unicode"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
)

// method selects how issues are compared. All three share one interface, so their cost and quality can be compared.
type method string

const (
	exactText  method = "exact"
	lexical    method = "lexical"
	structural method = "structural"
)

// similarPair is two issues with a score from 0 to 1.
type similarPair struct {
	A     int     `json:"a"`
	B     int     `json:"b"`
	Score float64 `json:"score"`
}

// Tracking tags such as [ABC-12]. A tag such as [iOS] is part of the subject.
var trackingTag = jsre.Compile(`\[(?:[A-Z]{1,10}-\d{1,6}|[MP]\d{1,2})\]`, "")

func untag(title string) string {
	if !strings.Contains(title, "[") {
		return title
	}
	return trackingTag.ReplaceString(title, " ")
}

func problemOf(x *Issue) string {
	if o := x.Parsed.Objective; o != nil {
		return unitSlice(x.Body, o.Start, o.End)
	}
	return cutUnits(x.Body, 3000)
}

// exactKey is equal after case, spacing, punctuation and tracking tags are ignored. Comparison signs change the meaning, so they stay.
func exactKey(x *Issue) string {
	s := untag(x.Title) + "\n" + x.Body
	if isASCII(s) {
		s = strings.ToLower(s)
	} else {
		s = cases.Lower(language.Und).String(s)
	}
	return strings.Join(strings.FieldsFunc(s, func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsNumber(r) && r != '<' && r != '>' && r != '='
	}), " ")
}

func setOf(list []string) map[string]bool {
	out := make(map[string]bool, len(list))
	for _, x := range list {
		out[x] = true
	}
	return out
}

// namesOf are the terms that make two items about different things, even when every other word is equal.
func namesOf(x *Issue) map[string]bool {
	out := map[string]bool{}
	for _, s := range x.Parsed.Symbols {
		out[s.Name] = true
	}
	for _, m := range x.Parsed.Mentions {
		out[m.Path] = true
	}
	for _, m := range x.Parsed.OwnedPaths {
		out[m.Path] = true
	}
	return out
}

var sentenceEnd = jsre.Compile(`[.!?]\s|\n`, "")
var aboutProcess = jsre.Compile(`\b(?:own(?:s|ed|ership)?|depends|blocked)\b`, "i")
var inBrackets = jsre.Compile(`\([^)]*\)`, "")

// sentences are whole sentences of the problem text. The same sentence about the same files is a strong sign.
func sentences(x *Issue) map[string]bool {
	out := map[string]bool{}
	for _, s := range sentenceEnd.Split(shadow(problemOf(x))) {
		if aboutProcess.Test(s) {
			continue
		}
		if strings.Contains(s, "(") {
			s = inBrackets.ReplaceString(s, " ")
		}
		if w := words(s); len(w) >= 5 {
			out[strings.Join(w, " ")] = true
		}
	}
	return out
}

// row holds the weighted terms of one item. Term numbers follow the sort order of the words, so every sum has one fixed order.
type row struct {
	terms   []int32
	weights []float64
}

type vectorSet struct {
	df   []int32 // how many items have a term
	rows []row
}

// vectors weighs the words of all items. Counting runs in parallel. The numbers are the same on every run and machine.
func vectors(items []*Issue) vectorSet {
	n := len(items)
	counts := make([]map[string]int, n)
	_ = each(n, func(i int) error {
		tf, title := map[string]int{}, words(untag(items[i].Title))
		for _, w := range title {
			tf[w] += 3 // the title counts three times: twice more than in the text
		}
		for _, w := range words(problemOf(items[i])) {
			tf[w]++
		}
		counts[i] = tf
		return nil
	})
	df := map[string]int32{}
	for _, tf := range counts {
		for w := range tf {
			df[w]++
		}
	}
	names := make([]string, 0, len(df))
	for w := range df {
		names = append(names, w)
	}
	slices.Sort(names) // words are ASCII, so the order of bytes is the order of code units
	id, v := make(map[string]int32, len(names)), vectorSet{make([]int32, len(names)), make([]row, n)}
	for i, w := range names {
		id[w], v.df[i] = int32(i), df[w]
	}
	_ = each(n, func(i int) error {
		r := row{terms: make([]int32, 0, len(counts[i])), weights: make([]float64, len(counts[i]))}
		for w := range counts[i] {
			r.terms = append(r.terms, id[w])
		}
		slices.Sort(r.terms)
		norm := 0.0
		for k, t := range r.terms {
			s := float64((1 + ln(float64(counts[i][names[t]]))) * ln(1+float64(n)/float64(v.df[t])))
			r.weights[k] = s
			norm += float64(s * s)
		}
		if norm = math.Sqrt(norm); norm == 0 {
			norm = 1
		}
		for k := range r.weights {
			r.weights[k] /= norm
		}
		v.rows[i] = r
		return nil
	})
	return v
}

// product adds in term order, so the result does not depend on which item comes first.
// The conversion keeps the compiler from joining a multiplication and an addition, which rounds differently on some machines.
func product(a, b row) float64 {
	dot := 0.0
	for i, j := 0, 0; i < len(a.terms) && j < len(b.terms); {
		switch d := a.terms[i] - b.terms[j]; {
		case d == 0:
			dot += float64(a.weights[i] * b.weights[j])
			i++
			j++
		case d < 0:
			i++
		default:
			j++
		}
	}
	return dot
}

// overlap is the share of common members. It is false when both sets are empty.
func overlap(a, b map[string]bool) (float64, bool) {
	if len(a) == 0 && len(b) == 0 {
		return 0, false
	}
	n := 0
	for x := range a {
		if b[x] {
			n++
		}
	}
	return float64(n) / float64(len(a)+len(b)-n), true
}

func meet(a, b map[string]bool) bool {
	for x := range a {
		if b[x] {
			return true
		}
	}
	return false
}

// roundTo rounds half up, as ECMAScript does.
func roundTo(x, scale float64) float64 {
	x *= scale
	f := math.Floor(x)
	if x-f >= 0.5 {
		f++
	}
	return f / scale
}

type posting struct {
	item   int32
	weight float64
}

// similarPairs scores pairs of issues. structural is the lexical score, lowered when the named files and symbols or the words
// of the titles differ, and at least 0.75 when the same sentence is said about the same files.
func similarPairs(items []*Issue, how method, least float64) []similarPair {
	n, out := len(items), []similarPair{}
	if how == exactText {
		keys := make([]string, n)
		_ = each(n, func(i int) error { keys[i] = exactKey(items[i]); return nil })
		by, order := map[string][]int{}, []string{}
		for i, k := range keys {
			if by[k] == nil {
				order = append(order, k)
			}
			by[k] = append(by[k], i)
		}
		for _, k := range order {
			for x, i := range by[k] {
				for _, j := range by[k][x+1:] {
					out = append(out, similarPair{items[i].Number, items[j].Number, 1})
				}
			}
		}
		return out
	}
	// Items that share a rare word are candidates. Words in more than a tenth of the items say little and cost most.
	v := vectors(items)
	most := max(20, float64(n)*0.1)
	rare := func(t int32) bool { return v.df[t] > 1 && float64(v.df[t]) <= most }
	post, common := make([][]posting, len(v.df)), make([]float64, n)
	for i, r := range v.rows {
		rest := 0.0
		for k, t := range r.terms {
			if rare(t) {
				post[t] = append(post[t], posting{int32(i), r.weights[k]})
			} else {
				rest += float64(r.weights[k] * r.weights[k])
			}
		}
		common[i] = math.Sqrt(rest)
	}
	var marks, titles, said []map[string]bool
	marked := map[string][]int32{}
	if how == structural {
		marks, titles, said = make([]map[string]bool, n), make([]map[string]bool, n), make([]map[string]bool, n)
		_ = each(n, func(i int) error {
			marks[i], titles[i], said[i] = namesOf(items[i]), setOf(words(untag(items[i].Title))), sentences(items[i])
			return nil
		})
		for i, m := range marks {
			for k := range m {
				marked[k] = append(marked[k], int32(i))
			}
		}
	}
	type space struct {
		sum   []float64
		named []bool
	}
	found := make([][]similarPair, n)
	_ = eachWith(n, func() space { return space{make([]float64, n), make([]bool, n)} }, func(i int, s space) error {
		var near, together []int32
		r := v.rows[i]
		for k, t := range r.terms {
			l := post[t]
			for q := len(l) - 1; q >= 0 && int(l[q].item) > i; q-- {
				j := l[q].item
				if s.sum[j] == 0 {
					near = append(near, j)
				}
				s.sum[j] += float64(r.weights[k] * l[q].weight)
			}
		}
		if marks != nil {
			for m := range marks[i] {
				l := marked[m]
				for q := len(l) - 1; q >= 0 && int(l[q]) > i; q-- {
					if j := l[q]; !s.named[j] {
						s.named[j] = true
						together = append(together, j)
					}
				}
			}
		}
		for _, j := range near {
			// The common words can add at most the product of their lengths. Most candidates end here.
			bound := s.sum[j] + float64(common[i]*common[j]) + 1e-9
			s.sum[j] = 0
			if bound < least && !s.named[j] {
				continue
			}
			dot := product(r, v.rows[j])
			m, some := 0.0, false
			if marks != nil {
				m, some = overlap(marks[i], marks[j])
			}
			// Below the limit, only the same sentence about the same files can still count.
			if dot < least && m < 0.5 {
				continue
			}
			score := dot
			if marks != nil {
				t, _ := overlap(titles[i], titles[j])
				share := 1.0
				if some {
					share = 0.6 + float64(0.4*m)
				}
				score = float64(dot*(0.7+float64(0.3*t))) * share
				if m >= 0.5 && meet(said[i], said[j]) {
					score = max(score, 0.75)
				}
			}
			if score >= least {
				found[i] = append(found[i], similarPair{items[i].Number, items[j].Number, roundTo(min(1, score), 1e4)})
			}
		}
		for _, j := range together {
			s.named[j] = false
		}
		return nil
	})
	out = slices.Concat(out, slices.Concat(found...))
	slices.SortFunc(out, func(x, y similarPair) int {
		return cmp.Or(cmp.Compare(y.Score, x.Score), cmp.Compare(x.A, y.A), cmp.Compare(x.B, y.B))
	})
	return out
}

// likeness tells how alike the words of one item are to every item, from 0 to 1, in the order of the items.
func (v vectorSet) likeness(at int) []float64 {
	out := make([]float64, len(v.rows))
	for i, r := range v.rows {
		out[i] = product(v.rows[at], r)
	}
	return out
}

func issuePointers(list []Issue) []*Issue {
	out := make([]*Issue, len(list))
	for i := range list {
		out[i] = &list[i]
	}
	return out
}

// ln is the natural logarithm of fdlibm, which the first implementation used. The one in the standard library can use other
// instructions on another processor, and the last bit of a score would depend on the machine.
func ln(x float64) float64 {
	const (
		ln2Hi = 6.93147180369123816490e-01
		ln2Lo = 1.90821492927058770002e-10
		lg1   = 6.666666666666735130e-01
		lg2   = 3.999999999940941908e-01
		lg3   = 2.857142874366239149e-01
		lg4   = 2.222219843214978396e-01
		lg5   = 1.818357216161805012e-01
		lg6   = 1.531383769920937332e-01
		lg7   = 1.479819860511658591e-01
	)
	// Only counts and their quotients come here, so x is positive and normal.
	bits := math.Float64bits(x)
	hx := int32(bits >> 32)
	k := hx>>20 - 1023
	hx &= 0x000fffff
	i := (hx + 0x95f64) & 0x100000
	x = math.Float64frombits(uint64(uint32(hx|(i^0x3ff00000)))<<32 | bits&0xffffffff)
	k += i >> 20
	f, dk := x-1, float64(k)
	if 0x000fffff&(2+hx) < 3 {
		if f == 0 {
			return float64(dk*ln2Hi) + float64(dk*ln2Lo)
		}
		r := float64(float64(f*f) * (0.5 - float64(0.33333333333333333*f)))
		if k == 0 {
			return f - r
		}
		return float64(dk*ln2Hi) - ((r - float64(dk*ln2Lo)) - f)
	}
	s := f / (2 + f)
	z := float64(s * s)
	i = hx - 0x6147a
	w := float64(z * z)
	j := 0x6b851 - hx
	t1 := float64(w * (lg2 + float64(w*(lg4+float64(w*lg6)))))
	t2 := float64(z * (lg1 + float64(w*(lg3+float64(w*(lg5+float64(w*lg7)))))))
	r := t2 + t1
	if i|j > 0 {
		h := float64(float64(0.5*f) * f)
		if k == 0 {
			return f - (h - float64(s*(h+r)))
		}
		return float64(dk*ln2Hi) - ((h - (float64(s*(h+r)) + float64(dk*ln2Lo))) - f)
	}
	if k == 0 {
		return f - float64(s*(f-r))
	}
	return float64(dk*ln2Hi) - ((float64(s*(f-r)) - float64(dk*ln2Lo)) - f)
}
