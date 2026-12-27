"""Signs for the synthetic people of one rehearsal, as the program of a host that holds the keys. It runs with the interpreter of the Python part.

signer.py KEYS answers the command `sign` of the process protocol. KEYS is a folder with one key for each name. An actor signs with its own
key only, and nothing else is signed than a request for a session and a decision. The keys are made for one run and approve nothing outside it.
"""

import sys
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from dsi_intelligence.core.canonical import canonical
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import serve
from guard import SESSION, text

AUTHORIZATION = "application/vnd.dsi.authorization.v1+json"


def envelope(key: Ed25519PrivateKey, name: str, kind: str, statement: Any) -> dict[str, Any]:
    body = canonical(statement).encode()
    signature = key.sign(f"DSSEv1 {len(kind)} {kind} {len(body)} ".encode() + body)
    return {"payloadType": kind, "payload": text(body), "signatures": [{"keyid": f"key-{name}", "sig": text(signature)}]}


def main(folder: Path) -> None:
    def sign(request: dict[str, Any]) -> Any:
        kind, statement = request["input"]["payload_type"], request["input"]["statement"]
        if request["command"] != "sign" or kind not in (SESSION, AUTHORIZATION):
            raise DsiError("refused", "nothing_to_sign")
        name = statement["actor"] if kind == SESSION else statement["decision"]["decided_by"]["id"]
        file = folder / f"{name}.pem"
        if file.name not in {p.name for p in folder.iterdir()}:
            raise DsiError("refused", "signer_unknown")
        key = load_pem_private_key(file.read_bytes(), None)
        assert isinstance(key, Ed25519PrivateKey)
        return {"envelope": envelope(key, name, kind, statement)}

    serve(sys.stdin.buffer, sys.stdout.buffer, sign)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
