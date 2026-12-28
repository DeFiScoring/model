"""Looks for model files and server programs that are already in the given folders. It starts, copies and downloads nothing.

A find is no approval. The result names local paths, so it is for the operator and belongs in no public place.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Sequence
from typing import Any

from .documents import Catalogue
from .files import FileProblem, check_files, gguf_facts, open_inside

Json = dict[str, Any]
#: File name of a program -> the backend that it is.
PROGRAMS = {"llama-server": "llama.cpp", "mlx_lm.server": "mlx-lm", "vllm": "vllm"}
_MAX_ENTRIES = 200_000
_PART = re.compile(r"(.+)-(\d{5})-of-(\d{5})\.gguf")


def _registered(folder: str, names: Sequence[str], catalogue: Catalogue | None) -> list[str]:
    """Names of the weights in the catalogue that these files are, byte for byte. A file of another size is not read."""
    out = []
    for w in catalogue.by["weights"].values() if catalogue else ():
        files = {os.path.basename(f["path"]): f for f in w["files"]}
        if set(files) != set(names):
            continue
        if not check_files(folder, [{**files[n], "path": n} for n in names]).problems:
            out.append(w["id"])
    return sorted(out)


def _config(folder: str) -> Json:
    """What a folder in the form of Hugging Face says about itself."""
    try:
        with open_inside(folder, "config.json") as f:
            c = json.loads(f.read(1024 * 1024))
    except (FileProblem, ValueError, RecursionError):
        return {"architecture": None, "max_context_tokens": None}
    names, context = (c.get("architectures"), c.get("max_position_embeddings")) if isinstance(c, dict) else (None, None)
    return {
        "architecture": names[0] if isinstance(names, list) and names and isinstance(names[0], str) else None,
        "max_context_tokens": context if type(context) is int and context > 0 else None,
    }


def _weights(folder: str, form: str, names: Sequence[str], catalogue: Catalogue | None) -> Json:
    out: Json = {
        "kind": "weights", "format": form, "folder": folder, "files": sorted(names), "size_bytes": None, "architecture": None, "max_context_tokens": None,
        "quantization": None, "problem": None, "registered_as": [],
    }
    size = 0
    try:
        for n in names:
            with open_inside(folder, n) as f:
                size += os.fstat(f.fileno()).st_size
        if form == "gguf":
            if (m := _PART.fullmatch(min(names))) and len(names) != int(m[3]):
                raise FileProblem("part_missing")
            with open_inside(folder, min(names)) as f:
                facts = gguf_facts(f)
            out |= {k: facts[k] for k in ("architecture", "max_context_tokens")} | {"quantization": facts["quantization"]["label"]}
        else:
            out |= _config(folder)
    except FileProblem as e:
        return {**out, "problem": e.code}
    except (OSError, ValueError, OverflowError):
        return {**out, "problem": "model_header_malformed"}
    return {**out, "size_bytes": size, "registered_as": _registered(folder, names, catalogue)}


def _program(folder: str, name: str) -> Json:
    problem = None
    try:
        with open_inside(folder, name) as f:
            if not os.fstat(f.fileno()).st_mode & 0o100:
                problem = "not_executable"
    except FileProblem as e:
        problem = e.code
    return {"kind": "runtime", "dialect": PROGRAMS[name], "folder": folder, "program": name, "problem": problem}


def _in_folder(folder: str, names: Sequence[str], catalogue: Catalogue | None) -> Iterator[Json]:
    models: dict[str, list[str]] = {}
    for n in names:
        if n.endswith(".gguf"):
            m = _PART.fullmatch(n)
            models.setdefault(f"{m[1]} of {m[3]}" if m else n, []).append(n)
    for group in models.values():
        yield _weights(folder, "gguf", group, catalogue)
    if tensors := [n for n in names if n.endswith(".safetensors")]:
        yield _weights(folder, "safetensors", tensors, catalogue)
    for n in names:
        if n in PROGRAMS:
            yield _program(folder, n)


def discover(folders: Sequence[str], *, catalogue: Catalogue | None = None) -> Json:
    """Links are named and not followed. `complete` is false when a folder could not be read or held too many entries."""
    found: list[Json] = []
    failed: list[OSError] = []
    seen = 0
    for top in sorted({os.path.abspath(f) for f in folders}):
        for folder, inner, names in os.walk(top, followlinks=False, onerror=failed.append):
            inner.sort()
            seen += len(inner) + len(names)
            if seen > _MAX_ENTRIES:
                break
            found += _in_folder(folder, sorted(names), catalogue)
    unique = {(f["folder"], f.get("program") or f["files"][0]): f for f in found}
    return {
        "schema": "dsi.model-discovery.v1", "complete": not failed and seen <= _MAX_ENTRIES, "found": [unique[k] for k in sorted(unique)],
        "note": "Nothing here is approved. A model needs a manifest, a profile and a signed admission before it may start.",
    }
