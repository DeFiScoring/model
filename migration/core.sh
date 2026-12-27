#!/bin/sh
# Shows that the core works without Node. The job "Native core" runs it in an image with
# Rust, Git and Python, with the repository at /repo, Go at /opt/go and uv in /opt/uv.
#
#   core.sh fetch    with a network: puts the locked packages of all languages into /packages
#   core.sh          without a network: everything else
set -eu
export PATH="/opt/go/bin:/opt/uv:$PATH" GOTOOLCHAIN=local GOFLAGS=-mod=readonly UV_PYTHON_DOWNLOADS=never
if [ "${1:-}" = fetch ]; then
  export HOME=/packages CARGO_HOME=/packages/cargo GOMODCACHE=/packages/go UV_CACHE_DIR=/packages/uv
  # A copy, because uv writes beside the project.
  copy=$(mktemp -d)
  cp -r /repo/native /repo/contracts "$copy"
  cd "$copy"
  cargo fetch --locked --manifest-path native/rust/Cargo.toml
  if [ -f native/go/go.mod ]; then (cd native/go && go mod download); fi
  if [ -f native/python/uv.lock ]; then (cd native/python && uv sync --quiet --locked --no-dev --no-editable); fi
  exit
fi
for name in node npm npx bun deno; do
  if command -v "$name"; then echo "$name must not be here" >&2; exit 1; fi
done
work=$(mktemp -d)
cp -r /packages "$work/packages"
export HOME="$work" CARGO_HOME="$work/packages/cargo" CARGO_NET_OFFLINE=true
export GOMODCACHE="$work/packages/go" GOPROXY=off UV_CACHE_DIR="$work/packages/uv" UV_OFFLINE=1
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
