# provider-workflows

Copy the three workflows below into your [Dekopon](https://github.com/dekopon-agents/dekopon) provider
to build and test its component and publish it to GitHub Releases and GHCR. Callers on `@main` pick up
changes here as soon as they merge. The separate `cut-release.yml` only cuts tags.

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

Outside `dekopon-agents/dekopon-provider-<name>`, set `jobs.ci.with.name` for upstream CI.
Even `other/dekopon-provider-toy` needs `name: toy`. Use the same name override in Release
under `jobs.release.with.name`.

If you override the name or your Cargo package differs from `dekopon-<name>-provider`, set
`with.package` on the calling job in all three files. Release from main infers the package
from the repository and never sees the other callers' `name`.

To release under another owner, fork provider-workflows. Replace `dekopon-agents` with your owner
throughout the three reusable workflows, including name and package derivation, shared checkouts,
the GHCR path and the attestation signer. Point all three callers' `uses` at your fork.

## Releases

Install a GitHub App that can push tags to the provider repository. GitHub starts **Release**
for the App's tag push but skips it for a push with `GITHUB_TOKEN`. In the provider repository,
create a `release` environment restricted to the `main` branch. Save the App ID as
`DEKOPON_RELEASE_APP_ID` and its private key as `DEKOPON_RELEASE_APP_KEY` in that environment's secrets.

Run **Release from main** on `main` with the full source commit ID in `sha` and an `X.Y.Z` version.
Set `publish_commit` to `now` to publish immediately. To preview first, leave it empty and inspect
the `release-preview` artifact. Run again with the same inputs, changing only `publish_commit`
to the preview's full `commit` ID. Publication stops if the computed ID differs.

By default, `v<version>` tags a new version commit whose parent is the chosen commit on `main`.
The branch stays put.

## The provider's half of the contract

- Pin the Rust channel, components and `wasm32-unknown-unknown` target in `rust-toolchain.toml`.
- Declare the provider package and your own `[profile.release]` in `Cargo.toml`. Put any extra
  Wasm-only flags on one line in `rustflags`.
- Set your dependency policy in `deny.toml` and keep your own WIT dependencies in `wit/`.
- Run SDK conformance tests against the built component at `DEKOPON_PROVIDER_COMPONENT`.
  Fail if it's unset so a passing suite can't skip the component. Read the version from
  `CARGO_PKG_VERSION` because releases change it.
- For optional build-time setup, export `wizer-initialize` from the core module with no arguments
  and no results. Every instance starts from the saved memory. Use no clock, randomness or host calls,
  and leave anything that must vary between calls for runtime.

## Build locally

Clone this repository beside the provider. Install `jq` and use `rustup` to install the provider's
Rust toolchain. Use the versions pinned in [CI](.github/workflows/ci.yml) for `wasm-tools` and,
if you export `wizer-initialize`, `wasmtime`.

From the provider root, substitute your provider name for `<name>`. For custom names, pass
`--name NAME --package PACKAGE` to `build.sh`.

```sh
../provider-workflows/build.sh
DEKOPON_PROVIDER_COMPONENT="$PWD/<name>-provider.wasm" cargo test --locked --workspace
```

## Size reports

The upstream size workflow requires `dekopon-agents/dekopon-provider-<name>` and looks for
`<name>-provider.wasm` even if you override `name` in CI. To get a size comment on pull requests,
add this job under `jobs` in the CI caller.

```yaml
  measure:
    needs: ci
    uses: dekopon-agents/provider-workflows/.github/workflows/size-measure.yml@main
    with:
      kind: provider
```

Put `.github/workflows/size-post.yml` on the default branch so GitHub can start it.

```yaml
name: Size report

on:
  workflow_run:
    workflows: [CI]
    types: [completed]

jobs:
  post:
    permissions:
      actions: read
      pull-requests: write
    uses: dekopon-agents/provider-workflows/.github/workflows/size-post.yml@main
    with:
      kind: provider
```

Fork and Dependabot pull requests get no comment. A missing or expired measurement for the
base commit on `main` leaves the comparison at `base unavailable`.

## Licence

Choose [MIT](LICENSE-MIT) or [Apache 2.0](LICENSE-APACHE).

[Report security issues privately](https://github.com/dekopon-agents/dekopon/security/advisories/new)
in the main Dekopon repository.
