# provider-workflows

The CI, release and cut-release workflows every Dekopon provider calls (cut-release also serves
dekopon, dekopon-console, vm-runner and cm). A provider repository
owns its source, its `Cargo.toml`, its `rust-toolchain.toml`, its `deny.toml` and its `wit/`
mirrors; everything else — the toolchain install, the pinned tools, the caching, the lints, the
reproducible component build (its CI byte-for-byte rebuild is paused for speed), the SBOM, the
release, the GHCR push and the anonymous attestation verification — lives here, once, and every
caller tracks it at `@main`: a change to shared CI is one commit here.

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

`.github/workflows/cut-release.yml`:

```yaml
name: Cut release

on:
  workflow_dispatch:
    inputs:
      tags:
        description: Space-separated tags to create on one commit
        type: string
        required: true
      sha:
        description: The commit on main to tag; empty means main's HEAD
        type: string
        default: ""
      dry_run:
        description: Check and create the tags without pushing them
        type: boolean
        default: true

permissions:
  contents: read

jobs:
  cut:
    uses: dekopon-agents/provider-workflows/.github/workflows/cut-release.yml@main
    with:
      tags: ${{ inputs.tags }}
      sha: ${{ inputs.sha }}
      package: dekopon-<name>-provider
      dry_run: ${{ inputs.dry_run }}
    secrets:
      DEKOPON_RELEASE_APP_ID: ${{ secrets.DEKOPON_RELEASE_APP_ID }}
      DEKOPON_RELEASE_APP_KEY: ${{ secrets.DEKOPON_RELEASE_APP_KEY }}
```

To release, merge the version bump to the provider's `main`, then dispatch Cut release with
`tags: vX.Y.Z` (`gh workflow run cut-release.yml -f tags=vX.Y.Z -f dry_run=false`). It refuses a commit
off `main`, an existing tag, or a tag whose version differs from `package`'s at that commit, then pushes
an annotated tag as the dekopon-release App, whose push starts the release workflow (a `GITHUB_TOKEN`
push would not). `require_head: true` additionally refuses anything but `main`'s HEAD. Pushing an
annotated tag by hand still works.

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

The CI check is `ci / validate`. The reusable CI and release workflows accept optional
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
