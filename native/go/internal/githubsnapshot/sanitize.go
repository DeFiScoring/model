package githubsnapshot

import (
	"encoding/base64"
	"slices"
	"strings"
	"unicode/utf16"

	"golang.org/x/text/unicode/norm"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Text from GitHub is written by anyone. It leaves here bounded, printable, without secrets and marked as data.
// Each pattern must take linear time, because anyone can send text that almost matches. So a pattern starts at
// a fixed word or at the first character of a run, never at every character of a run. A length limit on an open
// prefix is not a fix: a longer name would then hide its secret from the pattern.
//
// This follows sanitize.mjs with the changes of pull request 102.

type secret struct {
	name string
	re   *jsre.RE
	to   func(string) string
}

var signed = jsre.Compile(`(?:sig|signature|token|key)=[^\s]|x-amz-`, "i")

// Ordinary names such as "pypi-setup-guide-2026": words and short numbers, and at least one word.
var words, word = jsre.Compile(`^(?:sk|xapp|glpat|pypi)(?:[-_]+(?:[a-z]+|v?\d{1,4}))*[-_]*$`, ""), jsre.Compile(`[-_][a-z]{3}`, "")

func keepWords(m string) string {
	if words.Test(m) && word.Test(m) {
		return m
	}
	return "[token]"
}

// basicPair hides a name and a password in base64. Words such as "Basic configuration" have no colon inside.
func basicPair(m string) string {
	enc := strings.TrimRight(strings.TrimLeft(m[len("basic"):], " \t"), "=")
	if len(enc)%4 == 1 {
		enc = enc[:len(enc)-1]
	}
	b, err := base64.RawStdEncoding.DecodeString(enc)
	if err != nil || slices.Index(b, ':') < 1 || slices.ContainsFunc(b, func(c byte) bool { return c < 0x20 || c > 0x7e }) {
		return m
	}
	return "[authorization]"
}

func signedURL(url string) string {
	if q := strings.IndexByte(url, '?'); q > 0 && signed.Test(url[q:]) {
		return "[signed_url]"
	}
	return url
}

var secrets = []secret{
	{"private_key", jsre.Compile(`-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)`, ""), nil},
	{"token", jsre.Compile(`(?<![A-Za-z0-9])(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|xapp-[\w-]{10,}|glpat-[\w-]{16,}|npm_[A-Za-z0-9]{30,}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|ya29\.[\w-]{20,}|GOCSPX-[\w-]{16,}|glrt-[\w-]{16,}|SG\.[\w-]{16,}\.[\w-]{16,}|hf_[A-Za-z0-9]{20,}|pypi-[\w-]{20,}|dop_v1_[A-Za-z0-9]{20,}|whsec_[A-Za-z0-9+/=]{16,}|shp(?:at|ss|ca)_[A-Za-z0-9]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{8,}(?:\.[\w-]*)*)`, ""), keepWords},
	{"token", jsre.Compile(`(?<![A-Za-z0-9])\d{8,10}:[\w-]{35}(?![\w-])`, ""), nil},
	{"token", jsre.Compile(`(?<![\w-])[MNO][\w-]{22,27}\.[\w-]{6}\.[\w-]{27,45}(?![\w-])`, ""), nil},
	{"authorization", jsre.Compile(`\bbasic[ \t]+[A-Za-z0-9+/]{8,1000}={0,2}`, "i"), basicPair},
	{"credential", jsre.Compile(`\b(?:password|passphrase|secret|token|api key|access key|private key)[ \t]+(?:is|was)[ \t]*:?[ \t]*["'`+"`"+`]?(?=[^\s"'`+"`"+`]{0,200}\d)[^\s"'`+"`"+`]{6,}`, "i"), nil},
	{"bearer", jsre.Compile(`\bbearer[ \t]+(?=[A-Za-z._~+/-]{0,200}\d)[A-Za-z0-9._~+/-]{16,}=*`, "i"), nil},
	{"webhook", jsre.Compile(`https?://hooks\.slack\.com/(?:services|workflows|triggers)/[^\s)>\]]*`, "i"), nil},
	{"authorization", jsre.Compile(`\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*[:=]\s*[^\n]+`, "i"), nil},
	{"credential", jsre.Compile(`(?:password|passwd|passphrase|\bpwd|secret|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)["']?\s*[:=]\s*["']?(?!(?:string|number|boolean|required|optional|undefined|null)\b|\.{0,2}/)[^\s"',;]{6,}`, "i"), nil},
	{"url_credentials", jsre.Compile(`(?<![a-z0-9+.-])[a-z0-9+.-]+://[^\s/@]+@[^\s]+`, "i"), nil},
	{"signed_url", jsre.Compile(`https?://[^\s]+`, "i"), signedURL},
	{"drive_link", jsre.Compile(`\bhttps?://(?:drive|docs)\.google\.com/[^\s)>\]]*`, "i"), nil},
	{"hex_key", jsre.Compile(`\b(?:0x)?[0-9a-fA-F]{64}\b`, ""), nil},
	{"email", jsre.Compile(`(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+`, ""), nil},
	{"home_path", jsre.Compile(`(?:/(?:home|Users)/|[A-Za-z]:\\Users\\)[^\s:"']+`, ""), nil},
}

func (s secret) strip(text string) string {
	return s.re.Replace(text, func(m jsre.Match) string {
		if s.to == nil {
			return "[" + s.name + "]"
		}
		return s.to(m.Text)
	})
}

var ansi = jsre.Compile(`\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\)?|[@-Z\\-_])`, "")

func dropControl(s string) string {
	return strings.Map(func(r rune) rune {
		if r <= 8 || r >= 0xb && r <= 0x1f || r >= 0x7f && r <= 0x9f {
			return -1
		}
		return r
	}, s)
}

// Unicode 17.0, read from the runtime of the first implementation, so that both keep the same characters.
var pictographic = [][2]rune{{0xa9, 0xa9}, {0xae, 0xae}, {0x203c, 0x203c}, {0x2049, 0x2049}, {0x2122, 0x2122}, {0x2139, 0x2139}, {0x2194, 0x2199}, {0x21a9, 0x21aa}, {0x231a, 0x231b}, {0x2328, 0x2328}, {0x23cf, 0x23cf}, {0x23e9, 0x23f3}, {0x23f8, 0x23fa}, {0x24c2, 0x24c2}, {0x25aa, 0x25ab}, {0x25b6, 0x25b6}, {0x25c0, 0x25c0}, {0x25fb, 0x25fe}, {0x2600, 0x2604}, {0x260e, 0x260e}, {0x2611, 0x2611}, {0x2614, 0x2615}, {0x2618, 0x2618}, {0x261d, 0x261d}, {0x2620, 0x2620}, {0x2622, 0x2623}, {0x2626, 0x2626}, {0x262a, 0x262a}, {0x262e, 0x262f}, {0x2638, 0x263a}, {0x2640, 0x2640}, {0x2642, 0x2642}, {0x2648, 0x2653}, {0x265f, 0x2660}, {0x2663, 0x2663}, {0x2665, 0x2666}, {0x2668, 0x2668}, {0x267b, 0x267b}, {0x267e, 0x267f}, {0x2692, 0x2697}, {0x2699, 0x2699}, {0x269b, 0x269c}, {0x26a0, 0x26a1}, {0x26a7, 0x26a7}, {0x26aa, 0x26ab}, {0x26b0, 0x26b1}, {0x26bd, 0x26be}, {0x26c4, 0x26c5}, {0x26c8, 0x26c8}, {0x26ce, 0x26cf}, {0x26d1, 0x26d1}, {0x26d3, 0x26d4}, {0x26e9, 0x26ea}, {0x26f0, 0x26f5}, {0x26f7, 0x26fa}, {0x26fd, 0x26fd}, {0x2702, 0x2702}, {0x2705, 0x2705}, {0x2708, 0x270d}, {0x270f, 0x270f}, {0x2712, 0x2712}, {0x2714, 0x2714}, {0x2716, 0x2716}, {0x271d, 0x271d}, {0x2721, 0x2721}, {0x2728, 0x2728}, {0x2733, 0x2734}, {0x2744, 0x2744}, {0x2747, 0x2747}, {0x274c, 0x274c}, {0x274e, 0x274e}, {0x2753, 0x2755}, {0x2757, 0x2757}, {0x2763, 0x2764}, {0x2795, 0x2797}, {0x27a1, 0x27a1}, {0x27b0, 0x27b0}, {0x27bf, 0x27bf}, {0x2934, 0x2935}, {0x2b05, 0x2b07}, {0x2b1b, 0x2b1c}, {0x2b50, 0x2b50}, {0x2b55, 0x2b55}, {0x3030, 0x3030}, {0x303d, 0x303d}, {0x3297, 0x3297}, {0x3299, 0x3299}, {0x1f004, 0x1f004}, {0x1f02c, 0x1f02f}, {0x1f094, 0x1f09f}, {0x1f0af, 0x1f0b0}, {0x1f0c0, 0x1f0c0}, {0x1f0cf, 0x1f0d0}, {0x1f0f6, 0x1f0ff}, {0x1f170, 0x1f171}, {0x1f17e, 0x1f17f}, {0x1f18e, 0x1f18e}, {0x1f191, 0x1f19a}, {0x1f1ae, 0x1f1e5}, {0x1f201, 0x1f20f}, {0x1f21a, 0x1f21a}, {0x1f22f, 0x1f22f}, {0x1f232, 0x1f23a}, {0x1f23c, 0x1f23f}, {0x1f249, 0x1f25f}, {0x1f266, 0x1f321}, {0x1f324, 0x1f393}, {0x1f396, 0x1f397}, {0x1f399, 0x1f39b}, {0x1f39e, 0x1f3f0}, {0x1f3f3, 0x1f3f5}, {0x1f3f7, 0x1f3fa}, {0x1f400, 0x1f4fd}, {0x1f4ff, 0x1f53d}, {0x1f549, 0x1f54e}, {0x1f550, 0x1f567}, {0x1f56f, 0x1f570}, {0x1f573, 0x1f57a}, {0x1f587, 0x1f587}, {0x1f58a, 0x1f58d}, {0x1f590, 0x1f590}, {0x1f595, 0x1f596}, {0x1f5a4, 0x1f5a5}, {0x1f5a8, 0x1f5a8}, {0x1f5b1, 0x1f5b2}, {0x1f5bc, 0x1f5bc}, {0x1f5c2, 0x1f5c4}, {0x1f5d1, 0x1f5d3}, {0x1f5dc, 0x1f5de}, {0x1f5e1, 0x1f5e1}, {0x1f5e3, 0x1f5e3}, {0x1f5e8, 0x1f5e8}, {0x1f5ef, 0x1f5ef}, {0x1f5f3, 0x1f5f3}, {0x1f5fa, 0x1f64f}, {0x1f680, 0x1f6c5}, {0x1f6cb, 0x1f6d2}, {0x1f6d5, 0x1f6e5}, {0x1f6e9, 0x1f6e9}, {0x1f6eb, 0x1f6f0}, {0x1f6f3, 0x1f6ff}, {0x1f7da, 0x1f7ff}, {0x1f80c, 0x1f80f}, {0x1f848, 0x1f84f}, {0x1f85a, 0x1f85f}, {0x1f888, 0x1f88f}, {0x1f8ae, 0x1f8af}, {0x1f8bc, 0x1f8bf}, {0x1f8c2, 0x1f8cf}, {0x1f8d9, 0x1f8ff}, {0x1f90c, 0x1f93a}, {0x1f93c, 0x1f945}, {0x1f947, 0x1f9ff}, {0x1fa58, 0x1fa5f}, {0x1fa6e, 0x1faff}, {0x1fc00, 0x1fffd}}

var emojiModifier = [][2]rune{{0x1f3fb, 0x1f3ff}}

var arabic = [][2]rune{{0x600, 0x604}, {0x606, 0x60b}, {0x60d, 0x61a}, {0x61c, 0x61e}, {0x620, 0x63f}, {0x641, 0x64a}, {0x656, 0x66f}, {0x671, 0x6dc}, {0x6de, 0x6ff}, {0x750, 0x77f}, {0x870, 0x891}, {0x897, 0x8e1}, {0x8e3, 0x8ff}, {0xfb50, 0xfd3d}, {0xfd40, 0xfdcf}, {0xfdf0, 0xfdff}, {0xfe70, 0xfe74}, {0xfe76, 0xfefc}, {0x10e60, 0x10e7e}, {0x10ec2, 0x10ec7}, {0x10ed0, 0x10ed8}, {0x10efa, 0x10eff}, {0x1ee00, 0x1ee03}, {0x1ee05, 0x1ee1f}, {0x1ee21, 0x1ee22}, {0x1ee24, 0x1ee24}, {0x1ee27, 0x1ee27}, {0x1ee29, 0x1ee32}, {0x1ee34, 0x1ee37}, {0x1ee39, 0x1ee39}, {0x1ee3b, 0x1ee3b}, {0x1ee42, 0x1ee42}, {0x1ee47, 0x1ee47}, {0x1ee49, 0x1ee49}, {0x1ee4b, 0x1ee4b}, {0x1ee4d, 0x1ee4f}, {0x1ee51, 0x1ee52}, {0x1ee54, 0x1ee54}, {0x1ee57, 0x1ee57}, {0x1ee59, 0x1ee59}, {0x1ee5b, 0x1ee5b}, {0x1ee5d, 0x1ee5d}, {0x1ee5f, 0x1ee5f}, {0x1ee61, 0x1ee62}, {0x1ee64, 0x1ee64}, {0x1ee67, 0x1ee6a}, {0x1ee6c, 0x1ee72}, {0x1ee74, 0x1ee77}, {0x1ee79, 0x1ee7c}, {0x1ee7e, 0x1ee7e}, {0x1ee80, 0x1ee89}, {0x1ee8b, 0x1ee9b}, {0x1eea1, 0x1eea3}, {0x1eea5, 0x1eea9}, {0x1eeab, 0x1eebb}, {0x1eef0, 0x1eef1}}

func in(set [][2]rune, r rune) bool {
	_, ok := slices.BinarySearchFunc(set, r, func(e [2]rune, r rune) int {
		if r < e[0] {
			return 1
		} else if r > e[1] {
			return -1
		}
		return 0
	})
	return ok
}

var invisible = [][2]rune{{0xad, 0xad}, {0x34f, 0x34f}, {0x61c, 0x61c}, {0x115f, 0x1160}, {0x17b4, 0x17b5}, {0x180b, 0x180f}, {0x200b, 0x200b}, {0x200e, 0x200f}, {0x2028, 0x202e}, {0x2060, 0x206f}, {0x2800, 0x2800}, {0x3164, 0x3164}, {0xfeff, 0xfeff}, {0xffa0, 0xffa0}, {0xfff9, 0xfffb}, {0xe0000, 0xe007f}, {0xe0100, 0xe01ef}}

// dropHidden removes invisible and direction-changing characters, which can hide text from the person who reviews it.
// Variation selectors and joiners stay only inside an emoji or an Arabic word.
func dropHidden(s string) string {
	if !strings.ContainsFunc(s, func(r rune) bool { return r >= 0xad }) {
		return s
	}
	rs := []rune(s)
	at := func(i int) rune {
		if i < 0 || i >= len(rs) {
			return -1
		}
		return rs[i]
	}
	out := make([]rune, 0, len(rs))
	for i, r := range rs {
		before, after := at(i-1), at(i+1)
		drop := false
		switch {
		case r >= 0xfe00 && r <= 0xfe0f:
			digit := before >= '0' && before <= '9' || before == '#' || before == '*'
			keycap := digit && r == 0xfe0f && after == 0x20e3
			drop = !in(pictographic, before) && !keycap
		case r == 0x200d:
			joined := in(pictographic, before) || (before == 0xfe0f || in(emojiModifier, before)) && in(pictographic, at(i-2))
			drop = !joined || !in(pictographic, after)
		case r == 0x200c:
			drop = !in(arabic, before) || !in(arabic, after)
		default:
			drop = in(invisible, r)
		}
		if !drop {
			out = append(out, r)
		}
	}
	return string(out)
}

var fenceForm = jsre.Compile("^[ \t>]{0,12}(`{3,}|~{3,})", "")
var indented = jsre.Compile(`^(?: {4}|\t)`, "")

// inCode is true when a comment opens inside a code span or block. GitHub shows that text and what follows it.
func inCode(text string) bool {
	fence := ""
	for l := range strings.SplitSeq(text, "\n") {
		if m := fenceForm.Find(l); m != nil {
			f := m.Groups[1].Text
			if fence == "" {
				fence = f
			} else if f[0] == fence[0] && len(f) >= len(fence) {
				fence = ""
			}
		}
		if strings.Contains(l, "<!--") && (fence != "" || indented.Test(l) || strings.Contains(l, `\<!--`) || strings.Contains(l, "``")) {
			return true
		}
		if oddTicks(l, -1) {
			return true
		}
	}
	return false
}

// oddTicks is true when an odd number of back quotes stands before a comment and one follows at last or later. A negative last asks for none.
func oddTicks(text string, last int) bool {
	parts := strings.Split(text, "<!--")
	ticks, at := 0, 0
	for _, x := range parts[:len(parts)-1] {
		ticks += strings.Count(x, "`")
		at += len(x) + 4
		if ticks%2 == 1 && (last < 0 || last >= at) {
			return true
		}
	}
	return false
}

var tagComment = jsre.Compile(`<[a-z][^<>]*<!--`, "i")
var attrComment = jsre.Compile(`<[a-z][^<>]{0,500}?=[ \t]{0,5}(?:"[^"]*<!--|'[^']*<!--)`, "i")

// A link or a link definition: its address, and its title in quotes or brackets, also with a line break before it.
// Each part ends at a mark or has a limit.
var linked = jsre.Compile(`\](?:\(|:)[ \t\n]{0,20}(?:[^\s()<][^\s()]{0,2000}?<!--|(?:<[^<>\n]{0,2000}>|[^\s<][^\s]{0,2000})[ \t\n]{1,20}(?:"(?:[^"\\]|\\[^])*?<!--|'(?:[^'\\]|\\[^])*?<!--|\((?:[^()\\]|\\[^])*?<!--))`, "")
var paragraphs = jsre.Compile(`\n[ \t]*\n`, "")

// inSpan does the same for a code span over several lines of one paragraph, and for an attribute or a link in angle brackets.
func inSpan(text string) bool {
	if !strings.Contains(text, "<!--") {
		return false
	}
	if tagComment.Test(text) || attrComment.Test(text) || linked.Test(text) {
		return true
	}
	return slices.ContainsFunc(paragraphs.Split(text), func(p string) bool {
		last := strings.LastIndexByte(p, '`')
		return last >= 0 && oddTicks(p, last)
	})
}

// units is the length in UTF-16 code units, which the limits of the format count.
func units(s string) int {
	n := 0
	for _, r := range s {
		n += utf16.RuneLen(r)
	}
	return n
}

func cutUnits(s string, n int) string {
	for i, r := range s {
		if n -= utf16.RuneLen(r); n < 0 {
			return s[:i]
		}
	}
	return s
}

// Clean is a sanitized text. Truncated is true whenever something may be missing.
type Clean struct {
	Text       string   `json:"text"`
	Redactions []string `json:"redactions"`
	Truncated  bool     `json:"truncated"`
}

var comment = jsre.Compile(`<!--([\s\S]*?)(?:-->|$)`, "")

// Sanitize bounds a text, removes what a reader cannot see and replaces secrets by their kind.
func Sanitize(value string, limit int) Clean {
	value = strings.ToValidUTF8(value, "\ufffd")
	// Bound the work first. Text past this point is never used.
	bound := max(limit*8, 65536)
	text, long := cutUnits(value, bound), units(value) > bound
	removed := map[string]bool{}
	strip := func(name string, f func(string) string) {
		next := f(text)
		if next != text {
			removed[name] = true
		}
		text = next
	}
	text = norm.NFC.String(text)
	text = strings.ReplaceAll(strings.ReplaceAll(text, "\r\n", "\n"), "\r", "\n")
	strip("ansi", func(s string) string { return ansi.ReplaceString(s, "") })
	strip("hidden_characters", dropHidden)
	strip("control_characters", dropControl)
	// Before the secrets, because a comment inside a word would hide the word from the patterns.
	// GitHub shows a comment that stands in a code span, and one that nobody closed can be a part of the text. Then something is missing here.
	shown := inCode(text) || inSpan(text) || strings.LastIndex(text, "<!--") > strings.LastIndex(text, "-->")
	// A second start inside a comment means that the first one may have been shown text.
	twice := slices.ContainsFunc(comment.FindAll(text), func(m jsre.Match) bool { return strings.Contains(m.Groups[1].Text, "<!--") })
	strip("html_comment", func(s string) string { return comment.ReplaceString(s, "") })
	// Taking a comment out can join the parts of another one. Nothing after that point is trusted.
	joined := strings.Index(text, "<!--")
	if joined >= 0 {
		text = text[:joined]
	}
	for _, s := range secrets {
		strip(s.name, s.strip)
	}
	points := []rune(trimSpace(text))
	c := Clean{Redactions: []string{}, Truncated: joined >= 0 || shown || twice || len(points) > limit || long}
	c.Text = string(points[:min(limit, len(points))])
	for k := range removed {
		c.Redactions = append(c.Redactions, k)
	}
	slices.SortFunc(c.Redactions, wire.Compare)
	return c
}

func isSpace(r rune) bool {
	switch {
	case r >= 9 && r <= 13, r == 0x20, r == 0xa0, r == 0x1680, r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000, r == 0xfeff:
		return true
	}
	return false
}

func trimSpace(s string) string { return strings.TrimFunc(s, isSpace) }

// CleanPath is a repository path without hidden characters and secrets. Each segment is cleaned alone, so the directory stays right.
// altered tells that the real path differs, so a comparison with it proves nothing.
func CleanPath(value string) (path string, altered bool) {
	parts := strings.Split(strings.ToValidUTF8(value, "\ufffd"), "/")
	for i, p := range parts {
		p = dropControl(dropHidden(ansi.ReplaceString(p, "")))
		for _, s := range secrets {
			if s.name == "token" || s.name == "credential" {
				p = s.strip(p)
			}
		}
		parts[i] = p
	}
	path = strings.Join(parts, "/")
	return path, path != value
}

// Line is one line of sanitized text for a title, a name or a label.
func Line(value string, limit int) string {
	return Sanitize(strings.Join(strings.FieldsFunc(" "+value+" ", isSpace), " "), limit).Text
}
