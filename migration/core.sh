#!/bin/sh
# Shows that the core works without Node. The job "Native core" runs it in an image with
# Rust, Git and Python, with the repository at /repo and the fetched Rust packages at /packages.
set -eu
for name in node npm npx bun deno; do
  if command -v "$name"; then echo "$name must not be here" >&2; exit 1; fi
done
work=$(mktemp -d)
export HOME="$work" CARGO_HOME="$work/cargo" CARGO_NET_OFFLINE=true
mkdir -p "$CARGO_HOME"
cp -r /packages "$CARGO_HOME/registry"
git config --global --add safe.directory '*'
# Only what is committed counts, so the check runs on a clone.
git clone --quiet /repo "$work/model"
cd "$work/model"
# The image has the pinned compiler. rust-toolchain.toml also asks for the formatter, which the job "Native contracts" runs.
RUSTUP_TOOLCHAIN=$(sed -n 's/^channel = "\(.*\)"/\1/p' native/rust/rust-toolchain.toml)
export RUSTUP_TOOLCHAIN
(cd native/rust && cargo test --locked --no-fail-fast)
python3 -m unittest discover -s migration -p 'test_*.py'
python3 migration/check_legacy.py
python3 migration/ledger.py
python3 migration/install.py install --prefix "$work/dsi"
python3 migration/install.py verify --prefix "$work/dsi"
"$work/dsi/bin/dsi" ownership
# After the removal there is nothing left to rehearse. Then no JavaScript may come back.
if git ls-files --error-unmatch package.json >/dev/null 2>&1; then
  python3 migration/rehearse.py --dsi "$work/dsi/bin/dsi"
else
  python3 migration/check_legacy.py --cutover
fi
