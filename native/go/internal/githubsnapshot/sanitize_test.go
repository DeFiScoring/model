package githubsnapshot

import (
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestSanitizeMatchesTheFirstImplementation(t *testing.T) {
	b, err := os.ReadFile("testdata/sanitize.v1.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Source string `json:"source"`
		Cases  []struct {
			Text  string `json:"text"`
			Max   int    `json:"max"`
			Clean Clean  `json:"clean"`
			Line  string `json:"line"`
			Path  struct {
				Path    string `json:"path"`
				Altered bool   `json:"altered"`
			} `json:"path"`
		} `json:"cases"`
	}
	if err := wire.Decode(b, &v); err != nil || len(v.Cases) < 1000 {
		t.Fatal(err, len(v.Cases))
	}
	bad := 0
	for _, c := range v.Cases {
		got, line := Sanitize(c.Text, c.Max), Line(c.Text, c.Max)
		path, altered := CleanPath(c.Text)
		if !reflect.DeepEqual(got, c.Clean) || line != c.Line || path != c.Path.Path || altered != c.Path.Altered {
			if bad++; bad < 6 {
				t.Errorf("%q\n got %+v %q %q\nwant %+v %q %q", c.Text, got, line, path, c.Clean, c.Line, c.Path.Path)
			}
		}
	}
	if bad > 0 {
		t.Errorf("%d of %d differ", bad, len(v.Cases))
	}
}

func TestSanitizeStaysFastOnTextThatAlmostMatches(t *testing.T) {
	for _, unit := range []string{"a", "sk-", "a.", "<a ", "](", "`", "<!--", "basic ", "password", "http://", "a@", "\u200d", "<a =\"", "-----BEGIN " + "PRIVATE KEY-----", "](a \"", "[MNO]", "secret is "} {
		start := time.Now()
		Sanitize(strings.Repeat(unit, 65536/len(unit)), 500)
		if d := time.Since(start); d > 3*time.Second {
			t.Errorf("%q took %v", unit, d)
		} else if d > 200*time.Millisecond {
			t.Logf("%q took %v", unit, d)
		}
	}
}

func TestASecretRightAfterAForeignLetterIsFound(t *testing.T) {
	for _, before := range []string{"\u0130", "\u017f", "\u00e9", "\u5b57"} {
		if got := Sanitize(before+"Bearer "+strings.Repeat("ab1", 8), 500).Text; got != before+"[bearer]" {
			t.Errorf("%q", got)
		}
	}
}
