"""Reads installed model files without following a link, and compares them with a manifest. It writes and fetches nothing."""

from __future__ import annotations

import hashlib
import os
import stat
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from ..core.canonical import sha256
from ..core.errors import DsiError

_NOFOLLOW = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
_MAX_LISTED = 10_000


class FileProblem(DsiError):
    def __init__(self, code: str) -> None:
        super().__init__("refused", code)


def _stamp(s: os.stat_result) -> tuple[int, ...]:
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _directory(root: str) -> int:
    """Open an absolute directory one component at a time without following links."""
    if not os.path.isabs(root):
        raise FileProblem("root_not_absolute")
    try:
        at = os.open("/", _NOFOLLOW | os.O_DIRECTORY)
        try:
            for part in root.split("/"):
                if part in ("", "."):
                    continue
                inner = os.open(part, _NOFOLLOW | os.O_DIRECTORY, dir_fd=at)
                os.close(at)
                at = inner
        except BaseException:
            os.close(at)
            raise
    except OSError:
        raise FileProblem("root_missing_or_link") from None
    return at


def open_inside(root: str, rel: str) -> BinaryIO:
    """Opens a regular file below root. No step of the way may be a link, so a file cannot be exchanged through one."""
    *folders, name = rel.split("/")
    if any(part in ("", ".", "..") for part in (*folders, name)):
        raise FileProblem("invalid_relative_path")
    at = _directory(root)
    try:
        for f in folders:
            inner = os.open(f, _NOFOLLOW | os.O_DIRECTORY, dir_fd=at)
            os.close(at)
            at = inner
        # Without O_NONBLOCK a named pipe would hold this process.
        fd = os.open(name, _NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
    except OSError:
        raise FileProblem("file_missing_or_link") from None
    finally:
        os.close(at)
    s = os.fstat(fd)
    if not stat.S_ISREG(s.st_mode):
        os.close(fd)
        raise FileProblem("not_a_file")
    if s.st_mode & 0o022:
        os.close(fd)
        raise FileProblem("writable_by_others")
    return os.fdopen(fd, "rb")


def listed(root: str) -> list[str]:
    """Every path below root that is no folder, links included."""
    out: list[str] = []
    def unreadable(_: OSError) -> None:
        raise FileProblem("folder_unreadable")

    visited = 0
    for folder, folders, names in os.walk(root, followlinks=False, onerror=unreadable):
        visited += 1
        links = [f for f in folders if os.path.islink(os.path.join(folder, f))]
        out += [os.path.relpath(os.path.join(folder, n), root) for n in (*names, *links)]
        if visited + len(out) > _MAX_LISTED:
            raise FileProblem("too_many_files")
    return out


def read_owned(file: str, limit: int = 8 * 1024 * 1024) -> bytes:
    """A file that decides which program runs. Only its owner may be able to change it."""
    parent, name = os.path.split(os.path.join(os.getcwd(), file))
    try:
        directory = _directory(parent)
        try:
            fd = os.open(name, _NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
    except (OSError, FileProblem):
        raise DsiError("usage", "input_unreadable") from None
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o022:
            raise DsiError("refused", "file_not_owned", "only its owner may write it")
        data = f.read(limit + 1)
        if _stamp(os.fstat(f.fileno())) != _stamp(s):
            raise DsiError("drift", "input_changed_while_reading")
    if len(data) > limit:
        raise DsiError("usage", "input_too_large")
    return data


@dataclass(frozen=True)
class Checked:
    """What was read. `problems` is empty only when every listed file has exactly the bytes of the manifest."""

    root: str
    problems: tuple[str, ...]
    stamps: Mapping[str, tuple[int, ...]] = field(repr=False)
    exact: bool = False

    def unchanged(self) -> bool:
        """A quick look before each use: the same files, untouched since they were hashed. It does not hash again."""
        if self.problems:
            return False
        try:
            if self.exact and set(listed(self.root)) != self.stamps.keys():
                return False
            for rel, stamp in self.stamps.items():
                with open_inside(self.root, rel) as f:
                    if _stamp(os.fstat(f.fileno())) != stamp:
                        return False
        except FileProblem:
            return False
        return True


def check_files(root: str, files: Sequence[Mapping[str, Any]], *, exact: bool = False) -> Checked:
    """exact: the folder may hold nothing else, because the server reads the whole folder and not only the listed files."""
    problems, stamps = set(), {}
    for f in files:
        try:
            with open_inside(root, f["path"]) as h:
                before = os.fstat(h.fileno())
                if before.st_size != f["size_bytes"]:
                    problems.add("size_differs")
                    continue
                found = hashlib.file_digest(h, "sha256").hexdigest()
                if _stamp(os.fstat(h.fileno())) != _stamp(before):
                    problems.add("changed_while_reading")
                elif found != f["sha256"]:
                    problems.add("digest_differs")
                else:
                    stamps[f["path"]] = _stamp(before)
        except FileProblem as e:
            problems.add(e.code)
    if exact and not problems:
        try:
            if set(listed(root)) != {f["path"] for f in files}:
                problems.add("unlisted_file")
        except FileProblem as e:
            problems.add(e.code)
    return Checked(root, tuple(sorted(problems)), stamps, exact)


_FIXED = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_STRING, _ARRAY = 8, 9
_MAX_TEXT, _MAX_ITEMS, _MAX_KEYS = 16 * 1024 * 1024, 10_000_000, 100_000
_MAX_HEADER_BYTES = 64 * 1024 * 1024
#: Names of llama.cpp for general.file_type. Any other number stays unknown.
_FILE_TYPES = {
    0: ("F32", 32), 1: ("F16", 16), 2: ("Q4_0", 4), 7: ("Q8_0", 8), 10: ("Q2_K", 2), 11: ("Q3_K_S", 3), 12: ("Q3_K_M", 3), 13: ("Q3_K_L", 3), 14: ("Q4_K_S", 4),
    15: ("Q4_K_M", 4), 16: ("Q5_K_S", 5), 17: ("Q5_K_M", 5), 18: ("Q6_K", 6),
}


class _Header:
    """The key-value part at the start of a GGUF file. Every length is bounded before it is used."""

    def __init__(self, f: BinaryIO) -> None:
        self._f = f
        start = f.tell()
        self._end = min(f.seek(0, os.SEEK_END), start + _MAX_HEADER_BYTES)
        f.seek(start)

    def _check_size(self, n: int) -> None:
        if self._f.tell() + n > self._end:
            raise FileProblem("model_header_malformed")

    def _take(self, n: int) -> bytes:
        self._check_size(n)
        data = self._f.read(n)
        if len(data) != n:
            raise FileProblem("model_header_malformed")
        return data

    def _number(self, code: str) -> Any:
        return struct.unpack(f"<{code}", self._take(struct.calcsize(f"<{code}")))[0]

    def _text(self) -> bytes:
        n = self._number("Q")
        if n > _MAX_TEXT:
            raise FileProblem("model_header_malformed")
        return self._take(n)

    def _value(self, kind: int, depth: int = 0) -> Any:
        if kind in _FIXED:
            return self._number(_FIXED[kind])
        if kind == _STRING:
            return self._text()
        if kind != _ARRAY or depth > 2:
            raise FileProblem("model_header_malformed")
        of, n = self._number("I"), self._number("Q")
        if n > _MAX_ITEMS:
            raise FileProblem("model_header_malformed")
        # Lists, such as the words of the tokenizer, are passed over.
        if of in _FIXED:
            size = n * struct.calcsize(f"<{_FIXED[of]}")
            self._check_size(size)
            self._f.seek(size, os.SEEK_CUR)
        else:
            for _ in range(n):
                self._value(of, depth + 1)
        return None

    def read(self) -> dict[str, Any]:
        if self._take(4) != b"GGUF" or self._number("I") not in (2, 3):
            raise FileProblem("model_header_malformed")
        self._number("Q")
        n = self._number("Q")
        if n > _MAX_KEYS:
            raise FileProblem("model_header_malformed")
        out: dict[str, Any] = {}
        for _ in range(n):
            key = self._text().decode("utf-8", "replace")
            if key in out:
                raise FileProblem("model_header_malformed")
            out[key] = self._value(self._number("I"))
        return out


def gguf_facts(f: BinaryIO) -> dict[str, Any]:
    """What the file says about itself: {architecture, template_sha256, max_context_tokens, quantization}. null when it does not say."""
    return _facts(_Header(f).read())


def _facts(kv: Mapping[str, Any]) -> dict[str, Any]:
    name, template, kind = kv.get("general.architecture"), kv.get("tokenizer.chat_template"), kv.get("general.file_type")
    architecture = name.decode("utf-8", "replace") if isinstance(name, bytes) else None
    context = kv.get(f"{architecture}.context_length")
    label, bits = _FILE_TYPES.get(kind, (None, None)) if type(kind) is int else (None, None)
    shards, number = kv.get("split.count", 1), kv.get("split.no")
    return {
        "architecture": architecture, "template_sha256": sha256(template) if isinstance(template, bytes) else None,
        "max_context_tokens": context if type(context) is int and context > 0 else None, "quantization": {"label": label, "bits": bits},
        "split_count": shards if type(shards) is int and shards > 0 else None,
        "split_number": number if type(number) is int and number >= 0 else None,
    }


def gguf_files_complete(root: str, files: Sequence[str], first: Mapping[str, Any]) -> bool:
    """Check that the numbered filenames and the shard headers describe a complete set."""
    count = first["split_count"]
    if count is None or count < 1 or len(files) != count:
        return False
    if count == 1:
        return first["split_number"] in (None, 0)
    name = min(files)
    suffix = f"-00001-of-{count:05d}.gguf"
    if not name.endswith(suffix) or first["split_number"] != 0:
        return False
    stem = name.removesuffix(suffix)
    expected = [f"{stem}-{i:05d}-of-{count:05d}.gguf" for i in range(1, count + 1)]
    if set(files) != set(expected):
        return False
    try:
        for index, path in enumerate(expected[1:], 1):
            with open_inside(root, path) as f:
                shard = gguf_facts(f)
            if shard["split_count"] != count or shard["split_number"] != index:
                return False
    except (FileProblem, OSError, ValueError, OverflowError):
        return False
    return True


def cache_bytes_per_token(f: BinaryIO) -> int | None:
    """Memory that llama.cpp needs for each token of context, with its default cache of 16-bit numbers. None when the file does not
    say enough, or when its architecture keeps another kind of state."""
    kv = _Header(f).read()
    name = kv.get("general.architecture")
    if not isinstance(name, bytes):
        return None
    own = {k.removeprefix(f"{name.decode('utf-8', 'replace')}."): v for k, v in kv.items()}
    if own.get("attention.causal") is False:
        return 0  # it reads a text once and keeps nothing for a next token
    if any(k.startswith(("ssm.", "wkv.")) or k.endswith("_mla") for k in own):
        return None

    def number(key: str, default: int | None = None) -> int | None:
        v = own.get(key, default)
        return v if type(v) is int and v > 0 else None

    layers, width, heads = number("block_count"), number("embedding_length"), number("attention.head_count")
    if layers is None or width is None or heads is None:
        return None
    groups = number("attention.head_count_kv", heads)
    key, value = number("attention.key_length", width // heads), number("attention.value_length", width // heads)
    return None if None in (groups, key, value) else 2 * layers * groups * (key + value)


def describe(root: str, paths: Sequence[str], form: str) -> dict[str, Any]:
    """The part of a manifest that can be read from installed files. Everything else is null, and a person has to fill it in."""
    files = []
    facts: dict[str, Any] = {"template_sha256": None, "max_context_tokens": None, "quantization": {"label": None, "bits": None}}
    for rel in paths:
        with open_inside(root, rel) as f:
            files.append({"path": rel, "size_bytes": os.fstat(f.fileno()).st_size, "sha256": hashlib.file_digest(f, "sha256").hexdigest()})
            if form == "gguf" and rel == paths[0]:
                f.seek(0)
                facts = gguf_facts(f)
    return {
        "format": form, "files": files, "template_sha256": facts["template_sha256"], "max_context_tokens": facts["max_context_tokens"],
        "quantization": facts["quantization"],
    }
