"""Builds the native programs from a clean checkout and installs them side by side with earlier versions.

    python3 migration/install.py install --prefix DIR     build, install and switch to this commit
    python3 migration/install.py verify --prefix DIR      compare the active version with its manifest
    python3 migration/install.py rollback --prefix DIR    switch back to the version before

A switch replaces one link, so a command sees the old or the new version and never a mixture. Node is not used.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMIT = re.compile(r"[0-9a-f]{40}")


class InstallError(Exception):
    """A reason to stop. Nothing was switched."""


def text(argv: list[str], cwd: Path) -> str:
    return subprocess.run(argv, cwd=cwd, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def rust(root: Path, release: Path) -> None:
    """`dsi` is for people. The other programs, such as the authority host, are started by programs."""
    where = root / "native/rust"
    subprocess.run(["cargo", "build", "--locked", "--release", "--bins"], cwd=where, check=True)
    workspace = json.loads(text(["cargo", "metadata", "--locked", "--no-deps", "--format-version", "1"], where))
    for target in (t for package in workspace["packages"] for t in package["targets"] if "bin" in t["kind"]):
        name = target["name"]
        shutil.copy2(Path(workspace["target_directory"]) / "release" / name, release / ("bin" if name == "dsi" else "libexec/dsi") / name)


def go(root: Path, release: Path) -> None:
    out = release / "libexec/dsi/dsi-engineering"
    subprocess.run(["go", "build", "-trimpath", "-o", str(out), "./cmd/dsi-engineering"], cwd=root / "native/go", check=True)


def python(root: Path, release: Path) -> None:
    home = release / "libexec/dsi/python"
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(home)}
    subprocess.run(["uv", "sync", "--locked", "--no-dev", "--no-editable", "--compile-bytecode"], cwd=root / "native/python", env=env, check=True)
    (release / "libexec/dsi/dsi-intelligence").symlink_to("python/bin/dsi-intelligence")


# The file that shows that a part exists in this checkout, and its builder. A part that is not merged yet is named in the manifest.
PARTS: Mapping[str, tuple[str, Callable[[Path, Path], None]]] = {
    "rust": ("native/rust/crates/dsi-cli/Cargo.toml", rust),
    "go": ("native/go/go.mod", go),
    "python": ("native/python/uv.lock", python),
}


def digests(release: Path) -> dict[str, str]:
    """Every file and link of a version. Compiled Python files can change, because Python writes them."""
    out: dict[str, str] = {}
    for path in sorted(release.rglob("*")):
        name = path.relative_to(release).as_posix()
        if path.is_symlink():
            out[name] = f"link:{os.readlink(path)}"
        elif path.is_file() and name != "manifest.json" and path.suffix != ".pyc":
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def problems(release: Path) -> list[str]:
    try:
        manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
        expected = manifest["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return ["no complete manifest"]
    found = digests(release)
    return [f"changed, missing or added: {name}" for name in sorted({*expected, *found}) if expected.get(name) != found.get(name)]


def point(link: Path, target: str) -> None:
    """Replaces a link in one step."""
    new = link.with_name(f".{link.name}.{os.getpid()}")
    new.unlink(missing_ok=True)
    new.symlink_to(target)
    new.replace(link)


def active(prefix: Path, name: str = "current") -> str | None:
    try:
        commit = Path(os.readlink(prefix / name)).name
    except OSError:
        return None
    return commit if COMMIT.fullmatch(commit) else None


def switch(prefix: Path, commit: str) -> None:
    found = problems(prefix / "releases" / commit)
    if found:
        raise InstallError(f"version {commit} is damaged: {found[0]}")
    before = active(prefix)
    if before == commit:
        return
    if before:
        point(prefix / "previous", f"releases/{before}")
    point(prefix / "current", f"releases/{commit}")
    (prefix / "bin").mkdir(exist_ok=True)
    point(prefix / "bin/dsi", "../current/bin/dsi")


def install(prefix: Path, root: Path = ROOT, parts: Mapping[str, tuple[str, Callable[[Path, Path], None]]] = PARTS) -> str:
    if text(["git", "status", "--porcelain"], root):
        raise InstallError("the checkout has changes that are not committed")
    commit = text(["git", "rev-parse", "HEAD"], root)
    release = prefix / "releases" / commit
    if (release / "manifest.json").exists():
        switch(prefix, commit)
        return commit
    # Without a manifest it is the rest of an installation that stopped, and nothing links to it.
    if release.exists():
        shutil.rmtree(release)
    (release / "bin").mkdir(parents=True)
    (release / "libexec/dsi").mkdir(parents=True)
    built = [name for name, (marker, _) in parts.items() if (root / marker).exists()]
    for name in built:
        parts[name][1](root, release)
    manifest = {"schema": "dsi.release.v1", "commit": commit, "parts": built, "missing": [n for n in parts if n not in built], "files": digests(release)}
    part = release / "manifest.json.part"
    part.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    part.replace(release / "manifest.json")
    switch(prefix, commit)
    return commit


def rollback(prefix: Path) -> str:
    before = active(prefix, "previous")
    if before is None:
        raise InstallError("there is no version to go back to")
    switch(prefix, before)
    return before


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("action", choices=["install", "verify", "rollback"])
    p.add_argument("--prefix", type=Path, required=True)
    a = p.parse_args()
    prefix = a.prefix.absolute()
    try:
        if a.action == "verify":
            commit = active(prefix)
            if commit is None:
                raise InstallError("nothing is installed")
            found = problems(prefix / "releases" / commit)
            print("\n".join(found) or f"{commit} is complete and unchanged")
            return 1 if found else 0
        commit = install(prefix) if a.action == "install" else rollback(prefix)
    except (InstallError, subprocess.CalledProcessError, OSError) as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 1
    print(f"active: {commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
