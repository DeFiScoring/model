"""Every test runs without a network. Unix sockets and loopback stay open, because local model servers use them."""

from __future__ import annotations

import socket
import subprocess
from pathlib import Path

import pytest

_connect, _connect_ex, _resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo


def _local(sock: socket.socket, address: object) -> bool:
    return sock.family == socket.AF_UNIX or (isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1", "localhost"))


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(self: socket.socket, address: object) -> None:
        if not _local(self, address):
            raise PermissionError("outbound network is blocked in tests")
        return _connect(self, address)

    def connect_ex(self: socket.socket, address: object) -> int:
        if not _local(self, address):
            raise PermissionError("outbound network is blocked in tests")
        return _connect_ex(self, address)

    def resolve(host: object, *a: object, **k: object) -> object:
        if host not in (None, "127.0.0.1", "::1", "localhost"):
            raise PermissionError("outbound network is blocked in tests")
        return _resolve(host, *a, **k)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)


class Repo:
    """A synthetic Git repository with a fixed identity and dates, so commit IDs are reproducible."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        dir.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in (
            ("NAME", "Synthetic"), ("EMAIL", "synthetic@example.invalid"), ("DATE", "2026-01-01T00:00:00Z"))}
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", **who}
        return subprocess.run(["git", "-C", str(self.dir), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | bytes | None], message: str = "change") -> str:
        """Writes files (None deletes) and commits. Returns the commit ID."""
        for name, content in files.items():
            f = self.dir / name
            if content is None:
                f.unlink()
                continue
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(content.encode() if isinstance(content, str) else content)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "--no-verify", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path / "repo")
