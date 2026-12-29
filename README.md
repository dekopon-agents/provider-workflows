# provider-workflows

The CI, release-from-main and release workflows every Dekopon provider calls. `cut-release.yml` serves
dekopon, dekopon-console, vm-runner, cm and the providers that don't call `release-from-main.yml` yet. A provider repository
owns its source, its `Cargo.toml`, its `rust-toolchain.toml`, its `deny.toml` and its `wit/`
mirrors; everything else — the toolchain install, the pinned tools, the caching, the lints, the
reproducible component build (its CI byte-for-byte rebuild is paused for speed), the SBOM, the
release, the GHCR push and attestation verification — lives here. Callers on `@main` pick up changes
on merge. Pinned callers pick them up when they update their pin.

## Callers

`.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  ci:
    uses: dekopon-agents/provider-workflows/.github/workflows/ci.yml@main
```

`.github/workflows/release.yml`:

```yaml
name: Release

on:
  push:
    tags:
      - "v*"

concurrency:
  group: release-${{ github.ref_name }}
  cancel-in-progress: false

jobs:
  release:
    uses: dekopon-agents/provider-workflows/.github/workflows/release.yml@main
    permissions:
      contents: write
      id-token: write
      attestations: write
      packages: write
```

`.github/workflows/release-from-main.yml`:

```yaml
name: Release from main
run-name: Release ${{ inputs.version }} ${{ inputs.publish_commit == '' && 'preview' || 'publish' }} ${{ inputs.sha }}

on:
  workflow_dispatch:
    inputs:
      sha:
        description: The commit on main to release, in full
        type: string
        required: true
      version:
        description: X.Y.Z
        type: string
        required: true
      publish_commit:
        description: Leave empty to preview, enter now to publish immediately, or enter the full commit ID from a preview
        type: string
        default: ""

permissions:
  contents: read

jobs:
  release:
    uses: dekopon-agents/provider-workflows/.github/workflows/release-from-main.yml@main
    with:
      sha: ${{ inputs.sha }}
      version: ${{ inputs.version }}
      publish_commit: ${{ inputs.publish_commit }}
    secrets:
      DEKOPON_RELEASE_APP_ID: ${{ secrets.DEKOPON_RELEASE_APP_ID }}
      DEKOPON_RELEASE_APP_KEY: ${{ secrets.DEKOPON_RELEASE_APP_KEY }}
```

## Releases

A release needs no pull request. Dispatch Release from main with the full source SHA on `main`,
the requested version and `publish_commit: now` to push the tag in one dispatch. To review first, leave
`publish_commit` empty and download the `release-preview` artifact. Dispatch again with the
preview's full commit ID in `publish_commit`. Publishing stops if the computed ID has changed.

By default the workflow tags a new commit on top of the selected commit with
`v<version>`. It sets the version in `Cargo.toml` and in every `Cargo.lock` that names the package.
If there is a `CHANGELOG.md`, it adds the entries gained since the last release and the title of
each commit that left the changelog alone. On `main` the version stays as it is and "Unreleased" is never emptied.
A test must not name the version: it reads `CARGO_PKG_VERSION`.

Set these optional inputs under `with` in the `release-from-main.yml` caller. Use the same values
for preview and publish. The first release for a tag prefix includes the full history through the selected commit.

| Input | Effect |
| --- | --- |
| `package` | Select a Cargo package. Defaults to `dekopon-<name>-provider` from the repository name. Use `"-"` to tag the source commit unchanged. |
| `tag_prefix` | Prefix the version with this string (default `v`). Only tags with this prefix and an X.Y.Z version count toward the previous release. |
| `version_files` | Whitespace-separated paths to extra tracked files, relative to the repository root. Each must have exactly one YAML `version: X.Y.Z` line. Indentation, quotes and comments are preserved. Defaults to no extra files. |

For example, set `package: vm-runner` and `version_files: openapi.yaml` to update the runner and
its API together. For a guest release, set `package: "-"` and `tag_prefix: guest-v` and omit
`version_files`. This tags the selected commit as `guest-v<version>` without changing the runner or changelog.

The dekopon-release App pushes the tag, which starts the release workflow. A `GITHUB_TOKEN` push would not.
The final check downloads public assets anonymously and private assets with the job token. It uses
the job token to fetch attestation bundles, then verifies their signatures with credentials cleared.

Provider release notes start with the pushed OCI manifest digest. For example, the following
section precedes GitHub's generated notes for version `1.2.3` of the `toy` provider.

```markdown
## Container images

- `ghcr.io/dekopon-agents/provider-toy:1.2.3@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef`
```

## PR size reports

For core, add a measure caller at `.github/workflows/size-measure.yml`.

```yaml
name: Size measure

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  measure:
    uses: dekopon-agents/provider-workflows/.github/workflows/size-measure.yml@main
    with:
      kind: core
```

For a provider, add this job under `jobs:` in the existing `CI` caller shown above. It reads
the component artifact from the `ci` job in the same run.

```yaml
  measure:
    needs: ci
    uses: dekopon-agents/provider-workflows/.github/workflows/size-measure.yml@main
    with:
      kind: provider
```

For either repository, add `.github/workflows/size-post.yml` to the default branch. For a provider,
set `workflows: [CI]` and `kind: provider`.

```yaml
name: Size report

on:
  workflow_run:
    workflows: [Size measure]
    types: [completed]

jobs:
  post:
    permissions:
      actions: read
      pull-requests: write
    uses: dekopon-agents/provider-workflows/.github/workflows/size-post.yml@main
    with:
      kind: core
```

Same-repository PRs get one reporting-only comment tied to the measured SHA. Forks and Dependabot
are skipped. Core counts tracked Rust lines under `crates/`, excluding examples. Each line belongs to
test support, test, or production in that precedence order. Test paths and inline `#[cfg(test)]`
items contribute test lines. Byte-identical moves between counted paths count zero in the PR comparison.

Providers compare the existing PR CI merge build with the exact base SHA. The comment gives the
component length and the summed payload size of the custom `name` sections in embedded core modules.
Each main push with a successful component build publishes a separate size receipt for 90 days.
For adoption, rerun the latest main CI that includes the measure job. If the latest main CI
predates the caller change, the first main push with the measure job seeds the receipt. Older bases
with missing or expired receipts read `base unavailable`.

From this repository, print an epoch's `SIZE.md` row in revision, production, test, test support,
total order.

```sh
python3 ci/size_counter.py --repo ../dekopon HEAD
```

The compatibility count uses test paths only and includes examples.

```sh
python3 ci/size_counter.py --repo ../dekopon --path-method ea5c4730
```

## The provider's half of the contract

- `rust-toolchain.toml` — channel, `components`, `targets = ["wasm32-unknown-unknown"]`. The
  workflow installs exactly this and exports it as `RUSTUP_TOOLCHAIN`.
- `Cargo.toml` — the selected provider package, with its own
  `[profile.release]`. That profile is part of the shipped bytes.
- `deny.toml` — the dependency policy. Bans, licenses and sources are checked for every crate,
  advisories only for the crates a provider ships, not for its dev-dependencies.
- `clippy.toml` or `.clippy.toml` — optional. CI denies `unwrap`, `expect` and `panic!`
  on all host targets and in the Wasm library. The [shared defaults](ci/clippy.toml) allow
  all three in tests. A provider's own configuration replaces those defaults. On Rust 1.98.1,
  Clippy still checks plain helper functions under `tests/` even with the shared defaults.
- `wit/` — provider-owned WIT dependencies; the provider's `cargo test` runs SDK conformance
  against the built component, and the broker refuses components it cannot link at load.
- `rustflags` — optional, one line, wasm-only flags appended to the reproducibility set.
- Tests read the component path from `DEKOPON_PROVIDER_COMPONENT` and must fail (never skip,
  never return early) when it is unset. The workflow exports it after the build.

## Default naming

| Repository | `dekopon-agents/dekopon-provider-<name>` |
| --- | --- |
| Package | `dekopon-<name>-provider` |
| Component | `<name>-provider.wasm` (plus `<name>-provider.wasm.sha256`) |
| SBOM | `<name>-provider.cdx.json` |
| OCI | `ghcr.io/dekopon-agents/provider-<name>` |

The CI check is `ci / validate`. The reusable `ci.yml` and `release.yml` workflows accept optional
`name` and `package` under the caller's `with`. The name sets the artifact and OCI names
and is required when the repository falls outside the naming convention. If the package
input is omitted, it defaults to `dekopon-<name>-provider`.

## Build locally

Clone this repository next to the provider, then from the provider root:

```
../provider-workflows/build.sh
```

Pass `--name NAME` and `--package PACKAGE` for a provider with both names set in the
workflow. With only `--name`, the package defaults to `dekopon-<name>-provider`.
With only `--package`, the provider name is inferred from a conventionally named package.
A positional output path can follow the options.

It needs `rustup`, `jq`, and the `wasm-tools` version `.github/workflows/ci.yml` pins. It writes
`<name>-provider.wasm` and its `.sha256` into the provider root — the same bytes CI produces.

Export `wizer-initialize` (no arguments or results) from the core module to run setup once
at build time. This requires the `wasmtime` version pinned in `.github/workflows/ci.yml`.
Every instance starts with the saved memory. Use no clock, randomness or host calls, and
leave anything that must differ between calls for runtime.
