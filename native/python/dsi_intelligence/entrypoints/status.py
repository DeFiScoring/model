"""What this installation is and what is missing. Nothing here loads a model, opens a network or guesses a state."""

from __future__ import annotations

import platform
import sys
from importlib import metadata
from typing import Any

from .. import __version__
from ..core.authority import UnavailableAuthority
from ..core.canonical import digest
from ..core.contracts import CONTRACTS
from ..core.errors import DsiError
from ..core.resources import contract_file, contract_json
from ..core.state import STORES, state_root

_LIBRARIES = ("cryptography", "jsonschema", "referencing", "regex")


def version_line() -> str:
    return f"dsi-intelligence {__version__} (Python {platform.python_version()})"


def report() -> dict[str, Any]:
    try:
        root = state_root()
        stores: dict[str, Any] = {"status": "ok", "present": [s for s in STORES if (root / s).is_dir()]}
        open_ = [s for s in stores["present"] if (root / s).stat().st_mode & 0o077]
        if open_:
            stores = {**stores, "status": "refused", "readable_by_others": open_}
    except DsiError as e:
        stores = {"status": e.kind, "reason": e.code}
    return {
        "schema": "dsi.python-status.v1",
        "version": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
        "libraries": {n: metadata.version(n) for n in _LIBRARIES},
        "contracts": {
            "source": "packaged" if "_contracts" in contract_file("exit-codes.v1.json").parts else "checkout",
            "digest": digest({n: contract_json(f"schemas/{n}.v1.schema.json") for n in ("common", *CONTRACTS)}),
        },
        "private_state": stores,
        **UnavailableAuthority.status(),
        "model": "none qualified",
        "hosted_fallback": "disabled",
    }
