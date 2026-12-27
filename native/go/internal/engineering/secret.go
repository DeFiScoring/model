package engineering

import (
	"regexp"
	"strings"
)

// issued are credentials with a fixed prefix. The characters after it are letters and digits, and those of more. least counts them.
var issued = []struct {
	kind     string
	prefixes []string
	upper    bool // no small letters
	more     string
	least    int
}{
	{"github-token", []string{"gh" + "p_", "gh" + "o_", "gh" + "u_", "gh" + "s_", "gh" + "r_"}, false, "", 36},
	{"github-token", []string{"github" + "_pat_"}, false, "_", 40},
	{"aws-access-key", []string{"AK" + "IA", "AS" + "IA"}, true, "", 16},
	{"slack-token", []string{"xoxa-", "xoxb-", "xoxp-", "xoxr-", "xoxs-"}, false, "_-", 10},
	{"google-key", []string{"AI" + "za"}, false, "_-", 35},
	{"google-token", []string{"ya" + "29."}, false, "_-", 20},
	{"payment-key", []string{"sk_" + "live_", "sk_" + "test_", "rk_" + "live_", "rk_" + "test_"}, false, "", 16},
	{"model-api-key", []string{"sk" + "-"}, false, "_-", 32},
}

var (
	privateKeyRE = regexp.MustCompile("-----BEGIN[A-Z0-9 ]* PRIVATE" + " KEY")
	accountRE    = regexp.MustCompile(`["'](?:private_key|client_secret)["'][\s\x{0b}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}\x{feff}]*:`)
)

func alnum(c byte) bool {
	return c >= '0' && c <= '9' || c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z'
}

// secretKind is the kind of credential that a text seems to contain, or "". It never reports the value itself.
func secretKind(s string) string {
	if strings.Contains(s, "-----BEGIN") && privateKeyRE.MatchString(s) {
		return "private-key"
	}
	if accountRE.MatchString(s) {
		return "service-account"
	}
	for _, x := range issued {
		for _, prefix := range x.prefixes {
			for from := 0; ; {
				i := strings.Index(s[from:], prefix)
				if i < 0 {
					break
				}
				at := from + i
				from = at + 1
				n, rest := 0, s[at+len(prefix):]
				for n < len(rest) && n < x.least && (alnum(rest[n]) && (!x.upper || rest[n] < 'a') || strings.IndexByte(x.more, rest[n]) >= 0) {
					n++
				}
				if n == x.least && (at == 0 || !alnum(s[at-1])) {
					return x.kind
				}
			}
		}
	}
	return ""
}
