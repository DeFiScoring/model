"""Verify the synthetic payment capture against its pinned, read-only website source."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).parent


def read(path: Path):
    return json.loads(path.read_bytes())


def git(website, *args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(website), *args],
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"},
        stderr=subprocess.DEVNULL,
        timeout=30,
    )


def verify(website, capture=None):
    source = read(HERE / "payment_website_sources.json")
    subscription = read(HERE / "subscription_website_observed.json")
    refund = read(HERE / "refund_website_observed.json")
    revision = source["website_revision"]
    if revision != subscription["website_revision"] or revision != refund["website_revision"]:
        raise ValueError("fixture_revision_mismatch")
    if git(website, "rev-parse", "--verify", f"{revision}^{{tree}}").decode().strip() != source["tree"]:
        raise ValueError("website_tree_mismatch")
    for path, digest in source["sha256"].items():
        if hashlib.sha256(git(website, "show", f"{revision}:{path}")).hexdigest() != digest:
            raise ValueError("website_blob_mismatch")
    if capture is not None and (capture["revision"], capture["rows"], capture["refund"]) != (
        revision,
        subscription["observed"],
        refund["observed"],
    ):
        raise ValueError("website_observation_mismatch")
    return {
        "revision": revision,
        "source_files_verified": len(source["sha256"]),
        "subscription_observations": len(subscription["observed"]),
        "capture_compared": capture is not None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--website-git", type=Path, required=True)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.website_git, read(args.capture) if args.capture else None)
    except ValueError as error:
        reasons = ("fixture_revision_mismatch", "website_tree_mismatch", "website_blob_mismatch", "website_observation_mismatch")
        parser.exit(1, f"Payment evidence check failed ({error if str(error) in reasons else 'invalid_document'}).\n")
    except (OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Payment evidence check failed ({type(error).__name__}).\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
