"""Transition policy. This is a path guard, not a behavioral parity or security proof."""
import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys

SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".es6"}
LEGACY_ROOT = {"package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc", ".nvmrc", "eslint.config.mjs"}

def problems(paths, inventory, cutover=False):
    if inventory.get("schema") != "dsi.migration.inventory.v1":
        raise ValueError("invalid inventory schema")
    allowed = {row[0] for row in inventory["files"]}
    allowed.update(row["path"] for row in inventory["pending_candidates"])
    result = []
    for path in sorted(set(paths)):
        if PurePosixPath(path).suffix.lower() in SUFFIXES and (cutover or path not in allowed):
            result.append(("tracked_javascript", path))
        if cutover and path.lower() in LEGACY_ROOT:
            result.append(("legacy_root_config", path))
        if "node_modules" in {part.lower() for part in PurePosixPath(path).parts}:
            result.append(("committed_package", path))
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutover", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    inventory = json.loads((root / "migration" / "legacy-inventory.v1.json").read_text(encoding="utf-8"))
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, stdout=subprocess.PIPE).stdout
    paths = [p.decode("utf-8", errors="strict") for p in tracked.split(b"\0") if p]
    issues = problems(paths, inventory, args.cutover)
    for reason, path in issues:
        print(json.dumps({"reason": reason, "path": path}, ensure_ascii=True), file=sys.stderr)
    if not issues:
        print("Language migration path check: passed")
    return int(bool(issues))

if __name__ == "__main__":
    sys.exit(main())
