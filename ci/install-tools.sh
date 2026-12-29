#!/usr/bin/env bash
set -euo pipefail
fetch_tool() {
  local tool=$1 url=$2 sha=$3 dir="$RUNNER_TEMP/tools/$1"
  mkdir -p "$dir"
  curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
    "$url" --output "$RUNNER_TEMP/$tool.archive"
  echo "$sha  $RUNNER_TEMP/$tool.archive" | sha256sum --check --strict
  tar --extract --file "$RUNNER_TEMP/$tool.archive" --directory "$dir" --strip-components 1
  echo "$dir" >>"$GITHUB_PATH"
  export PATH="$dir:$PATH"
}

# Use the same pins in provider CI, tagged releases and the build fixture.
pin() {
  sed -n "s/^  $1: \"\(.*\)\"$/\1/p" "$(dirname "$0")/../.github/workflows/ci.yml"
}
WASM_TOOLS_VERSION=$(pin WASM_TOOLS_VERSION)
WASMTIME_VERSION=$(pin WASMTIME_VERSION)
fetch_tool wasm-tools \
  "https://github.com/bytecodealliance/wasm-tools/releases/download/v${WASM_TOOLS_VERSION}/wasm-tools-${WASM_TOOLS_VERSION}-x86_64-linux.tar.gz" \
  "$(pin WASM_TOOLS_SHA256)"
fetch_tool wasmtime \
  "https://github.com/bytecodealliance/wasmtime/releases/download/v${WASMTIME_VERSION}/wasmtime-v${WASMTIME_VERSION}-x86_64-linux.tar.xz" \
  "$(pin WASMTIME_SHA256)"
wasm-tools --version
wasmtime --version

if [[ ${1-} == --wasm-only ]]; then exit 0; fi
fetch_tool cargo-deny \
  "https://github.com/EmbarkStudios/cargo-deny/releases/download/${CARGO_DENY_VERSION}/cargo-deny-${CARGO_DENY_VERSION}-x86_64-unknown-linux-musl.tar.gz" \
  "$CARGO_DENY_SHA256"
fetch_tool cargo-cyclonedx \
  "https://github.com/CycloneDX/cyclonedx-rust-cargo/releases/download/cargo-cyclonedx-${CARGO_CYCLONEDX_VERSION}/cargo-cyclonedx-x86_64-unknown-linux-gnu.tar.xz" \
  "$CARGO_CYCLONEDX_SHA256"
cargo deny --version
cargo cyclonedx --version
