#!/usr/bin/env bash
set -euo pipefail

# Let Clippy discover the provider's own configuration when it has one.
if [[ ! -f clippy.toml && ! -f .clippy.toml ]]; then
  CLIPPY_CONF_DIR=$(cd "$(dirname "$0")" && pwd)
  export CLIPPY_CONF_DIR
fi

cargo clippy --locked "$@" -- -D warnings \
  -D clippy::unwrap_used -D clippy::expect_used -D clippy::panic
