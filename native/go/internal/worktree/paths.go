// Package worktree prepares, checks and removes the directory that a leased task writes in.
//
// It replaces src/isolation/worktree.mjs and the part of src/isolation/leased-job.mjs that does not execute anything. A tree is a set
// of plain files without a Git directory. It exists only while a lease covers it, and its content counts only after a check.
// Running a command is the work of the isolated runner (#115), which works on a copy and asks the authority itself.
package worktree

import (
	"slices"
	"strings"
)

// Credential and authority files that no role may name, at any depth.
var denied = []string{
	".git", ".ssh", ".aws", ".gnupg", ".docker", ".kube", ".netrc", ".npmrc", ".pypirc", ".dev.vars",
	".git-credentials", ".wrangler", "id_rsa", "id_ed25519", "credentials.json", ".password-store",
}

func isDenied(segment string) bool {
	s := strings.ToLower(segment)
	return slices.Contains(denied, s) || s == ".env" || strings.HasPrefix(s, ".env.") ||
		slices.ContainsFunc([]string{".pem", ".p12", ".pfx", ".keystore", ".jks"}, func(end string) bool { return strings.HasSuffix(s, end) })
}

// CheckRelativePath returns "" for an acceptable path, or else path_invalid, path_escape or path_credential. It only looks at the text.
func CheckRelativePath(p string) string {
	if p == "" || len(p) > 512 || strings.Trim(p, " ") != p {
		return "path_invalid"
	}
	// Printable ASCII only: no control characters, lookalikes or tricks of normalization. No %, so that nobody decodes a "..".
	for _, c := range []byte(p) {
		if c < 0x20 || c > 0x7e || strings.IndexByte(`\%:*?"<>|`, c) >= 0 {
			return "path_invalid"
		}
	}
	parts := strings.Split(p, "/")
	switch {
	case p[0] == '/', p[0] == '~', slices.Contains(parts, ".."):
		return "path_escape"
	case slices.ContainsFunc(parts, func(s string) bool { return s == "" || strings.HasSuffix(s, ".") || strings.HasSuffix(s, " ") }):
		return "path_invalid"
	case slices.ContainsFunc(parts, isDenied):
		return "path_credential"
	}
	return ""
}
