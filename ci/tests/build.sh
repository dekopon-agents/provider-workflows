#!/usr/bin/env bash
set -euo pipefail

build=$(cd "$(dirname "$0")/../.." && pwd)/build.sh
mkdir -p target
fixture=$(mktemp -d "$PWD/target/fixture.XXXXXX")
trap 'rm -rf "$fixture"' EXIT
cd "$fixture"
cat >Cargo.toml <<'EOF'
[package]
name = "dekopon-fixture-provider"
version = "0.1.0"
edition = "2021"
[lib]
crate-type = ["cdylib"]
path = "lib.rs"
EOF
channel=$(rustup show active-toolchain | cut -d' ' -f1)
printf '[toolchain]\nchannel = "%s"\n' "$channel" >rust-toolchain.toml
cargo generate-lockfile --offline

echo 'package test:fixture; world fixture { export answer: func() -> u32; }' >fixture.wit
wasm-tools component embed fixture.wit --only-custom -o wit.bin
cat >lib.rs <<'EOF'
use std::sync::atomic::{AtomicU32, Ordering};

#[used]
#[link_section = "component-type"]
static WIT: [u8; include_bytes!("wit.bin").len()] = *include_bytes!("wit.bin");

static VALUE: AtomicU32 = AtomicU32::new(0);
#[no_mangle]
pub extern "C" fn answer() -> u32 { VALUE.load(Ordering::Relaxed) }
include!("init.rs");
EOF
touch init.rs
"$build"
[[ $(wasmtime run --invoke 'answer()' fixture-provider.wasm) == 0 ]]

cat >init.rs <<'EOF'
#[export_name = "wizer-initialize"]
pub extern "C" fn init() { VALUE.fetch_add(42, Ordering::Relaxed); }
EOF
"$build"
[[ $(wasmtime run --invoke 'answer()' fixture-provider.wasm) == 42 ]]
sha256sum --check --strict fixture-provider.wasm.sha256
"$build" --name other --package dekopon-fixture-provider repeat.wasm
sha256sum --check --strict repeat.wasm.sha256
cmp fixture-provider.wasm repeat.wasm
[[ $(wasmtime run --invoke answer target/wasm32-unknown-unknown/release/dekopon_fixture_provider.wasm) == 0 ]]

cat >init.rs <<'EOF'
#[link(wasm_import_module = "fixture")]
extern "C" { fn forbidden_import(); }
#[export_name = "wizer-initialize"]
pub extern "C" fn init() { unsafe { forbidden_import() } }
EOF
if "$build" bad.wasm 2>error; then
  echo "expected the imported call to trap" >&2
  exit 1
fi
grep -F 'fixture::forbidden_import' error || { cat error >&2; exit 1; }
[[ ! -e bad.wasm ]]
