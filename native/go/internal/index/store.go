package index

import (
	"bufio"
	"crypto/sha256"
	"encoding/hex"
	json "encoding/json/v2"
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var (
	repoName  = regexp.MustCompile(`^[\w.-]+/[\w.-]+$`)
	commitHex = regexp.MustCompile(`^[0-9a-f]{40}$`)
)

func storedFile(dir, repo, commit string) (string, error) {
	owner, name, _ := strings.Cut(repo, "/")
	if !repoName.MatchString(repo) || owner == "." || owner == ".." || name == "." || name == ".." || !commitHex.MatchString(commit) {
		return "", wire.Fail(wire.Usage, "bad_index_key")
	}
	return filepath.Join(dir, owner+"__"+name, commit+".json"), nil
}

type stored struct {
	Digest      string      `json:"digest"`
	Facts       FactsByPath `json:"facts"`
	FactsDigest string      `json:"facts_digest"`
	Index       *Index      `json:"index"`
}

// Save writes an index below dir and returns the file. The first line of the file is the digest of the rest. A partial write is never visible.
func Save(dir string, b *Built) (path string, err error) {
	path, err = storedFile(dir, b.Index.Repo, b.Index.Commit)
	if err != nil {
		return "", err
	}
	failed := wire.Fail(wire.Unavailable, "index_not_written")
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return "", failed
	}
	f, err := os.CreateTemp(filepath.Dir(path), "."+filepath.Base(path)+".*.tmp") // for its owner only
	if err != nil {
		return "", failed
	}
	defer func() {
		_ = f.Close()
		_ = os.Remove(f.Name()) // gone after the rename
	}()
	w, h := bufio.NewWriterSize(f, 1<<16), sha256.New()
	_, _ = w.WriteString(strings.Repeat("0", 64) + "\n") // the digest comes last
	err = json.MarshalWrite(io.MultiWriter(w, h), stored{b.Digest, b.Facts, b.FactsDigest, b.Index})
	if err = errors.Join(err, w.Flush()); err != nil {
		return "", failed
	}
	if _, err = f.WriteAt([]byte(hex.EncodeToString(h.Sum(nil))), 0); err != nil {
		return "", failed
	}
	if err = errors.Join(f.Sync(), f.Close()); err != nil {
		return "", failed
	}
	if err = os.Rename(f.Name(), path); err != nil {
		return "", failed
	}
	return path, nil
}

// Load reads an index. A damaged file and an index of another extractor are refused, because other rules give other answers.
func Load(dir, repo, commit string) (*Built, error) {
	path, err := storedFile(dir, repo, commit)
	if err != nil {
		return nil, err
	}
	f, err := os.Open(path)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, wire.Fail(wire.Unavailable, "index_missing", "build it first")
	} else if err != nil {
		return nil, wire.Fail(wire.Unavailable, "index_not_readable")
	}
	defer func() { _ = f.Close() }()
	corrupt := wire.Fail(wire.Drift, "index_corrupt")
	r := bufio.NewReaderSize(f, 1<<16)
	want, err := r.ReadString('\n')
	if err != nil {
		return nil, corrupt
	}
	h := sha256.New()
	var s stored
	// The text is read once. Nothing of it is used before its digest is right.
	err = json.UnmarshalRead(io.TeeReader(r, h), &s)
	if err != nil {
		_, _ = io.Copy(h, r)
	}
	if hex.EncodeToString(h.Sum(nil))+"\n" != want {
		return nil, corrupt
	}
	if s.Index != nil && s.Index.Extractor.Digest != Extractor.Digest {
		return nil, wire.Fail(wire.Drift, "index_not_reusable", "the extractor changed, run a full build")
	}
	if err != nil || s.Index == nil || s.Index.Repo != repo || s.Index.Commit != commit {
		return nil, corrupt
	}
	return &Built{Index: s.Index, Digest: s.Digest, Facts: s.Facts, FactsDigest: s.FactsDigest}, nil
}
