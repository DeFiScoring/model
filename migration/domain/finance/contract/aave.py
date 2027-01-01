"""Asks the published Aave v3 contracts themselves, in a local virtual machine, and prints their answers as vectors.

The contracts are not in this repository. They are read from the pinned npm packages or the v3.7 source archive, and
compiled with the published compiler. The harness around them stands in for tokens and prices and calculates nothing.

    npm pack --ignore-scripts @aave-dao/aave-v3-origin@3.3.0     (and 3.4.0, 3.5.0, 3.6.0, @openzeppelin/contracts@5.1.0)
    curl -fsSL https://codeload.github.com/aave-dao/aave-v3-origin/tar.gz/cff15de6d1271b0c800fc001f4aea4c263e8a597 -o aave-v3.7-source.tgz
    npm install --ignore-scripts solc@0.8.27
    uv run --no-project --with py-evm==0.12.1b1 --with eth-abi==6.0.0 --with pycryptodome==3.24.1 \
        python migration/domain/finance/contract/aave.py --packages DIR --compiler node_modules/solc/solc.js \
        --release aave-v3.6 --count 60 --seed 1

This is not a review by a second person. It shows what the contracts answer for synthetic numbers and nothing else.
"""

import argparse
import hashlib
import json
import posixpath
import random
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PACKAGES = {
    "aave-v3.3": ("3.3.0", "1ded8990de7eee5086e19dfd0c273182a685bf55aa068773a5090cff74d401ec"),
    "aave-v3.4": ("3.4.0", "d82a71e00d8215430be15fe04ffc137dbbce94b81d03210aba8ff278a1cbcfb9"),
    "aave-v3.5": ("3.5.0", "20e192a5a153d9096328ecb3df4d56f874406c28f7c5c14b00cb3aa26f6a4914"),
    "aave-v3.6": ("3.6.0", "95086026ebe7eb2806519f24589beedd07837b1038205b2a841f78b6289f05a2"),
    "aave-v3.7": ("3.7.0", "4d926df5f6fe12100aaa8f26032cfc37026f623f4711ad938e1cedd3466bddf3"),
}
V37_ROOT = "aave-v3-origin-cff15de6d1271b0c800fc001f4aea4c263e8a597/"
OPEN_ZEPPELIN = ("openzeppelin-contracts-5.1.0.tgz", "fcddd83ee65457e2dd40d207010c885b45cdf6ea2360ca8c9d4cf2cca5e2b3b2")
COMPILER_SHA256 = "7e87916c4bcce617eaee6a515e77318b8d8d6a59137cae81fd4afbcf41a6abb7"
HERE = Path(__file__).resolve().parent
UNIT = 10**8
RAY = 10**27


def sources(path: Path, digest: str, prefix: str, archive_root: str = "package/") -> dict[str, str]:
    """Read the Solidity files under the verified archive root without extracting them."""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise SystemExit(f"another package than expected: {path.name}")
    found = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if member.isfile() and member.name.startswith(archive_root) and member.name.endswith(".sol"):
                found[prefix + member.name.removeprefix(archive_root)] = archive.extractfile(member).read().decode()
    return found


def closure(files: dict[str, str], first: list[str]) -> dict[str, dict[str, str]]:
    """The files that the first ones need."""
    todo, needed = list(first), {}
    while todo:
        name = todo.pop()
        if name in needed:
            continue
        needed[name] = {"content": files[name]}
        for target in re.findall(r"""^\s*(?:import|\})[^;'"]*['"]([^'"]+)['"];""", files[name], re.MULTILINE):
            todo.append(posixpath.normpath(posixpath.join(posixpath.dirname(name), target)) if target.startswith(".") else target)
    return needed


def harness(release: str) -> str:
    """Adapt only the layout of the harness to each published contract."""
    text = (HERE / "Harness.sol.txt").read_text()
    old = release == "aave-v3.3"
    for name, (now, before) in {
        "COUNT": ("", "reservesCount: 4, "),
        "STRATEGY": ("", "r.interestRateStrategyAddress = address(rates_);"),
        "LIQUIDATOR": ("liquidator: msg.sender, ", "reservesCount: 4, "),
        "BORROWER": ("borrower", "user"),
        "EMODE": ("borrowerEModeCategory", "userEModeCategory"),
        "LAST": (", interestRateStrategyAddress: address(rates_)", ""),
    }.items():
        text = text.replace(f"/*{name}*/", before if old else now)
    return text.replace("/*SENTINEL*/", "" if release == "aave-v3.7" else ", priceOracleSentinel: address(0)")


def compiled(options: argparse.Namespace) -> dict[str, dict]:
    version, digest = PACKAGES[options.release]
    if hashlib.sha256((options.compiler.parent / "soljson.js").read_bytes()).hexdigest() != COMPILER_SHA256:
        raise SystemExit("another compiler than expected")
    v37 = options.release == "aave-v3.7"
    archive = "aave-v3.7-source.tgz" if v37 else f"aave-dao-aave-v3-origin-{version}.tgz"
    files = sources(options.packages / archive, digest, "aave/", V37_ROOT if v37 else "package/")
    files |= sources(options.packages / OPEN_ZEPPELIN[0], OPEN_ZEPPELIN[1], "openzeppelin-contracts/contracts/")
    files["Harness.sol"] = harness(options.release)
    question = {
        "language": "Solidity",
        "sources": closure(files, ["Harness.sol"]),
        "settings": {
            "viaIR": True,
            "optimizer": {"enabled": True, "runs": 200},
            "evmVersion": "shanghai" if v37 else "cancun",
            "outputSelection": {"*": {"*": ["evm.bytecode.object", "evm.bytecode.linkReferences"]}},
        },
    }
    # Through files, because the compiler neither waits for a pipe nor empties one.
    with tempfile.TemporaryFile("w+") as asked, tempfile.TemporaryFile("w+") as told:
        json.dump(question, asked)
        asked.seek(0)
        command = ["node", str(options.compiler), "--standard-json"]
        subprocess.run(command, stdin=asked, stdout=told, check=False)
        told.seek(0)
        text = told.read()
    if "{" not in text:
        raise SystemExit("the compiler gave no answer")
    answer = json.loads(text[text.index("{") :])
    errors = [e["formattedMessage"] for e in answer.get("errors", []) if e["severity"] == "error"]
    if errors:
        raise SystemExit("\n".join(errors[:3]))
    return {f"{f}:{c}": x["evm"]["bytecode"] for f, cs in answer["contracts"].items() for c, x in cs.items()}


class Machine:
    """One contract in a chain of its own. Every question starts from the same state."""

    def __init__(self, code: dict[str, dict], contract: str) -> None:
        from eth import constants
        from eth.chains.base import MiningChain
        from eth.db.atomic import AtomicDB
        from eth.vm.forks.cancun import CancunVM

        self.me, self.code, self.libraries, self.made = b"\x11" * 20, code, {}, 0
        genesis = {
            "difficulty": 0,
            "gas_limit": 10**9,
            "timestamp": 1_700_000_000,
            "coinbase": constants.ZERO_ADDRESS,
            "mix_hash": constants.ZERO_HASH32,
            "extra_data": b"",
            "nonce": b"\0" * 8,
        }
        account = {"balance": 10**24, "nonce": 0, "code": b"", "storage": {}}
        chain = MiningChain.configure("Local", vm_configuration=((0, CancunVM),))
        self.vm = chain.from_genesis(AtomicDB(), genesis, {self.me: account}).get_vm()
        self.contract = self.create(contract)

    def message(self, to: bytes | None, data: bytes, code: bytes):
        from eth import constants
        from eth.vm.message import Message
        from eth_hash.auto import keccak

        state = self.vm.state
        self.made += to is None
        address = keccak(b"%d" % self.made)[12:] if to is None else None
        message = Message(
            gas=10**9,
            to=to or constants.CREATE_CONTRACT_ADDRESS,
            sender=self.me,
            value=0,
            data=data,
            code=code,
            create_address=address,
        )
        context = state.get_transaction_context_class()(gas_price=1, origin=self.me)
        run = state.computation_class.apply_message if to else state.computation_class.apply_create_message
        return run(state, message, context), address

    def create(self, name: str) -> bytes:
        text = self.code[name]["object"]
        for file, libraries in self.code[name]["linkReferences"].items():
            for library, places in libraries.items():
                key = f"{file}:{library}"
                if key not in self.libraries:
                    self.libraries[key] = self.create(key)
                for p in places:
                    end = (p["start"] + p["length"]) * 2
                    text = text[: p["start"] * 2] + self.libraries[key].hex() + text[end:]
        done, address = self.message(None, b"", bytes.fromhex(text))
        if done.is_error:
            raise SystemExit(f"{name} was not created: {done.error!r}")
        return address

    def ask(self, signature: str, values: list, out: list[str]) -> tuple[tuple | None, str, list]:
        """The answer, or the reason of the contract, and the events."""
        from eth_abi import decode, encode
        from eth_hash.auto import keccak

        types = [signature[signature.index("(") + 1 : -1]] if "[" in signature else signature[:-1].split("(")[1].split(",")
        before = self.vm.state.snapshot()
        data = keccak(signature.encode())[:4] + encode(types, values)
        done, _ = self.message(self.contract, data, self.vm.state.get_code(self.contract))
        raw = bytes(done.output)
        if done.is_error:
            answer = None, decode(["string"], raw[4:])[0] if raw[:4].hex() == "08c379a0" else raw.hex(), []
        else:
            answer = decode(out, raw), "", list(done.get_log_entries())
        self.vm.state.revert(before)
        return answer


HEALTHY = {"45", "930bb771"}  # HealthFactorNotBelowThreshold()
DUST = {"103", "b629b0e4"}  # MustNotLeaveDust()


def seizure(machine: Machine, r: random.Random, release: str) -> dict | None:
    """A call close to the places where the rules change: 1000, 2000, half of the debt, and health of 0.95 and 1."""
    from eth_abi import decode

    d_held, d_owed = r.choice([6, 8, 18]), r.choice([6, 8, 18])
    p_held, p_owed = r.choice([UNIT, 2000 * UNIT, r.randrange(1, 10**13)]), r.choice([UNIT, r.randrange(1, 10**13)])
    bonus = r.choice([10_000, 10_100, 10_500, 11_500, r.randrange(10_000, 12_001)])
    fee = r.choice([0, 1_000, 2_000, 10_000, r.randrange(0, 10_001)])
    threshold = r.randrange(1_000, min(9_900, 99_990_000 // bonus))
    worth = r.choice([r.randrange(1, 4_000), 1_000, 2_000, r.randrange(1_000, 3_000_000), r.randrange(1, 50)]) * UNIT
    worth += r.choice([0, 0, -1, 1, r.randrange(-(10**6), 10**6)])
    owed = max(1, worth * 10**d_owed // p_owed + r.choice([0, 0, 1, -1, r.randrange(-5, 6)]))
    other_debt = r.choice([0, 0, 0, worth, r.randrange(0, 3 * worth + 2)])
    debt = owed * p_owed // 10**d_owed + other_debt
    other_held = r.choice([0, 0, 0, r.randrange(0, debt + 1)])
    health = r.choice([0.95, 0.95, 1, r.uniform(0.3, 1), r.uniform(0.95, 1), r.uniform(0.5, 1.05)])
    held = max(0, int(health * debt) - other_held // 2) * 10_000 // threshold * 10**d_held // p_held
    held = max(1, held + r.choice([0, 0, 1, -1, r.randrange(-5, 6)]))
    almost = owed - 1_000 * UNIT * 10**d_owed // p_owed + r.choice([-1, 0, 1])
    cover = max(1, r.choice([owed * 2, owed, owed // 2, owed // 2 + 1, r.randrange(1, owed + 1), almost]))
    asked = [[held, d_held, p_held, threshold, bonus, fee, owed, d_owed, p_owed, other_debt, cover, other_held]]
    account, _, _ = machine.ask("account(uint256[12])", asked, ["uint256", "uint256"])
    if account is None:
        return None
    done, why, events = machine.ask("liquidate(uint256[12])", asked, ["uint256"])
    if done is None:
        names = {**dict.fromkeys(HEALTHY, "healthy"), **dict.fromkeys(DUST, "must_not_leave_dust")}
        answer = {"outcome": names.get(why, f"revert {why}")}
    else:
        call = next(data for _, topics, data in events if len(topics) == 4)
        repaid, taken, _, _ = decode(["uint256", "uint256", "address", "bool"], call)
        answer = {"outcome": "liquidated", "repaid": str(repaid), "to_liquidator": str(taken), "protocol_fee": str(done[0])}
    return {
        "question": {
            "release": release,
            "base_decimals": 8,
            "collateral": {
                "balance": str(held),
                "decimals": d_held,
                "price": str(p_held),
                "bonus_bps": bonus,
                "protocol_fee_bps": fee,
            },
            "debt": {"balance": str(owed), "decimals": d_owed, "price": str(p_owed)},
            "total_debt_base": str(account[0]),
            "health_factor_wad": str(account[1]),
            "debt_to_cover": str(cover),
        },
        "answer": answer,
    }


def rates(machine: Machine, r: random.Random, release: str) -> dict:
    """The kink is met exactly in a part of the cases, and some curves are refused."""
    best = r.choice([100, 9_900, 8_000, 9_000, r.randrange(100, 9_901), r.choice([99, 9_901])])
    base, low = r.choice([0, 0, r.randrange(0, 500)]), r.choice([0, 400, r.randrange(0, 2_000)])
    high = r.choice([low, r.randrange(low, 40_000), max(0, low - 1), 100_000 - base - low, 100_001 - base - low])
    debt = r.choice([0, r.randrange(1, 10**9), r.randrange(1, 10**27)])
    free = r.choice([0, debt * (10_000 - best) // best, r.randrange(0, 10**27), r.randrange(0, debt + 1)])
    deficit = r.choice([0, 0, r.randrange(0, debt + 1)])
    factor = r.choice([0, 1_000, 10_000, r.randrange(0, 10_001)])
    signature = "rates(uint256,uint256,uint256,uint256,uint256,uint256,uint256,uint256)"
    done, _, _ = machine.ask(signature, [best, base, low, high, deficit, free, debt, factor], ["uint256", "uint256"])
    return {
        "question": {
            "release": release,
            "curve": {"optimal_usage_bps": best, "base_bps": base, "slope_1_bps": low, "slope_2_bps": high},
            "available_liquidity": str(free),
            "total_debt": str(debt),
            "deficit": str(deficit),
            "reserve_factor_bps": factor,
        },
        "answer": {"refused": True} if done is None else {"supply_rate": str(done[0]), "borrow_rate": str(done[1])},
    }


def interest(machine: Machine, r: random.Random, release: str) -> dict:
    rate = r.choice([0, RAY // 20, RAY, 10 * RAY, r.randrange(0, 10**26), r.randrange(0, 10 * RAY)])
    seconds = r.choice([0, 1, 2, 12, 86_400, 31_536_000, r.randrange(0, 10**6), r.randrange(0, 10**9)])
    done, _, _ = machine.ask("interest(uint256,uint256)", [rate, seconds], ["uint256", "uint256"])
    return {
        "question": {"release": release, "annual_rate": str(rate), "seconds": seconds},
        "answer": {"linear": str(done[0]), "compound": str(done[1])},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--release", choices=PACKAGES, required=True)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()
    machine = Machine(compiled(options), "Harness.sol:Harness")
    for family in (seizure, rates, interest):
        r = random.Random(f"{options.release} {family.__name__} {options.seed}")
        for _ in range(options.count):
            case = family(machine, r, options.release)
            if case is not None:
                line = {"family": family.__name__, **case}
                sys.stdout.write(json.dumps(line, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
