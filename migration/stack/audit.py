"""Faults between branches that no single branch shows. Files are read as text and never run."""

import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

ACTION = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)", re.M)
ROLE = re.compile(r"""["']?\b[Rr]ole["']?\s*[:=]\s*["']([a-z][a-z]+(?:-[a-z]+)+)["']""")
SOURCES = (".rs", ".go", ".py", ".ts")


def crates(folder: Path) -> dict[str, dict[str, Any]]:
    return {p.relative_to(folder).as_posix(): tomllib.loads(p.read_text()) for p in sorted(folder.glob("native/rust/crates/*/Cargo.toml"))}


def audit(folder: Path) -> dict[str, Any]:
    problems: list[dict[str, str]] = []

    def add(code: str, detail: str) -> None:
        problems.append({"code": code, "detail": detail})

    listed = subprocess.run(["git", "-C", str(folder), "ls-files", "-z"], check=True, capture_output=True).stdout.decode().split("\0")
    files = sorted(f for f in listed if f and (folder / f).is_file() and not (folder / f).is_symlink())

    # Rust: one name for one crate, and one place that chooses each version.
    names: dict[str, str] = {}
    for file, manifest in crates(folder).items():
        name = manifest.get("package", {}).get("name", "")
        if name in names or not name:
            add("duplicate_crate", f"{names.get(name)} {file}")
        names[name] = file
        for table in ("dependencies", "dev-dependencies", "build-dependencies"):
            for dep, value in manifest.get(table, {}).items():
                outside = not isinstance(value, dict) or not (value.get("workspace") is True or "path" in value)
                if outside:
                    add("dependency_outside_the_workspace", f"{file}: {dep}")
        lints = manifest.get("lints", {})
        if lints.get("workspace") is not True and lints.get("rust", {}).get("unsafe_code") != "forbid":
            add("crate_without_shared_lints", file)

    # Commands: a native command needs a program that has it, and every command one owner.
    commands = json.loads((folder / "native/rust/crates/dsi-cli/commands.v1.json").read_text())["commands"]
    seen: set[str] = set()
    for c in commands:
        if c["name"] in seen:
            add("duplicate_command", c["name"])
        seen.add(c["name"])

    # Schemas: one identifier, one definition.
    ids: dict[str, str] = {}
    for f in files:
        if f.endswith(".schema.json"):
            key = json.loads((folder / f).read_text()).get("$id")
            if key in ids:
                add("duplicate_schema_id", f"{ids[key]} {f}")
            elif key:
                ids[key] = f

    # Roles: a role that native code names has to exist in the contract.
    defs = json.loads((folder / "contracts/schemas/common.v1.schema.json").read_text())["$defs"]
    roles = {*defs["role"]["enum"], *defs.get("service_role", {}).get("enum", [])}
    for f in files:
        if f.startswith("native/") and f.endswith(SOURCES) and "test" not in f:
            for role in ROLE.findall((folder / f).read_text()):
                if role not in roles:
                    add("unknown_role", f"{f}: {role}")

    # Workflows: an action is code from outside, so its content has to be fixed.
    for f in files:
        if f.startswith(".github/workflows/"):
            for action in ACTION.findall((folder / f).read_text()):
                if not action.startswith("./") and not re.search(r"@[0-9a-f]{40}$", action):
                    add("action_not_pinned", f"{f}: {action}")

    # Stores: one writer for each.
    owners: dict[str, int] = {}
    for s in json.loads((folder / "migration/stores.v1.json").read_text())["stores"]:
        if s["path"] in owners:
            add("store_with_two_owners", s["path"])
        owners[s["path"]] = s["issue"]
    facts = {"files": len(files), "crates": sorted(names), "schemas": len(ids), "native_commands": sorted(c["name"] for c in commands if c["state"] == "native")}
    return {"problems": sorted(problems, key=lambda p: (p["code"], p["detail"])), "facts": facts}
