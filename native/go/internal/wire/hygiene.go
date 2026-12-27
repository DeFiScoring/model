package wire

import (
	"regexp"
	"slices"
	"strings"
)

// Ownership is contracts/ownership.v1.json.
type Ownership struct {
	Schema string `json:"schema"`
	Paths  []struct {
		Prefix string `json:"prefix"`
		Issue  int    `json:"issue"`
	} `json:"paths"`
}

// OwnerOf is the issue with the longest prefix that covers a path, or 0.
func (o Ownership) OwnerOf(path string) int {
	best, issue := -1, 0
	for _, p := range o.Paths {
		if (path == p.Prefix || strings.HasSuffix(p.Prefix, "/") && strings.HasPrefix(path, p.Prefix)) && len(p.Prefix) > best {
			best, issue = len(p.Prefix), p.Issue
		}
	}
	return issue
}

// Check refuses a map that is malformed or names a prefix twice.
func (o Ownership) Check() error {
	if o.Schema != "dsi.ownership.v1" {
		return Fail(Usage, "bad_ownership")
	}
	seen := map[string]bool{}
	for _, p := range o.Paths {
		if p.Prefix == "" || strings.HasPrefix(p.Prefix, "/") || strings.Contains(p.Prefix, "..") {
			return Fail(Usage, "bad_prefix")
		}
		if seen[p.Prefix] {
			return Fail(Usage, "duplicate_prefix")
		}
		seen[p.Prefix] = true
	}
	return nil
}

var forbidden = []struct {
	problem string
	re      *regexp.Regexp
}{
	{"private_drive_locator", regexp.MustCompile(`(?:drive|docs)\.google\.com/(?:[\w/.-]*/)?(?:folders|d)/[\w-]{10,}`)},
	{"private_key", regexp.MustCompile(`-----BEGIN [A-Z ]*PRIVATE KEY-----`)},
	{"github_token", regexp.MustCompile(`\b(?:gh[opsur]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60,})`)},
	{"aws_access_key", regexp.MustCompile(`\b(?:AKIA|ASIA)[A-Z0-9]{16}\b`)},
	{"api_key", regexp.MustCompile(`\bsk-[A-Za-z0-9_-]{32,}`)},
}
var privatePath = regexp.MustCompile(`(?:^|/)(?:\.dsi|private|holdout)/|\.private\.json$|(?:^|/)\.env`)
var installed = regexp.MustCompile(`(?i)(?:^|/)node_modules(?:/|$)`)

// File is one file of a proposed change.
type File struct {
	Path string `json:"path"`
	Mode string `json:"mode"`
	Text string `json:"text"`
}

// FileProblem names one rule that a file breaks.
type FileProblem struct {
	Path    string `json:"path"`
	Problem string `json:"problem"`
}

// CheckFiles finds files without an owner, links, committed packages, private paths and credentials.
func CheckFiles(o Ownership, files []File) []FileProblem {
	found := []FileProblem{}
	for _, f := range files {
		add := func(when bool, problem string) {
			if when {
				found = append(found, FileProblem{f.Path, problem})
			}
		}
		add(o.OwnerOf(f.Path) == 0, "no_owner")
		add(privatePath.MatchString(f.Path), "private_path")
		add(installed.MatchString(f.Path), "installed_package")
		add(f.Mode == "120000" || f.Mode == "160000", "symlink_or_submodule")
		for _, r := range forbidden {
			add(r.re.MatchString(f.Text), r.problem)
		}
	}
	slices.SortStableFunc(found, func(a, b FileProblem) int { return Compare(a.Path+a.Problem, b.Path+b.Problem) })
	return found
}
