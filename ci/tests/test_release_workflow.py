import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
WORKFLOW = (WORKFLOWS / "release.yml").read_text()


def run_step(name, directory, workflow=WORKFLOW, cwd=None, **env):
    step = workflow.split(f"- name: {name}\n", 1)[1].split("        run: |\n", 1)[1]
    script = textwrap.dedent(re.match(r"(?:          .*\n)+", step)[0])
    subprocess.run(["bash", "-c", script], cwd=cwd or directory, check=True, capture_output=True, text=True,
                   env=dict(env, PATH=f"{directory}:{os.environ['PATH']}", RUNNER_TEMP=str(directory)))


class ReleaseWorkflow(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "dist").mkdir()
        self.layer = "a" * 64
        (self.root / "dist/toy.wasm.sha256").write_text(f"{self.layer}  toy.wasm\n")
        self.manifest = json.dumps({"layers": [{"digest": f"sha256:{self.layer}", "mediaType": "application/wasm"}]})
        (self.root / "upload").write_text(self.manifest)
        (self.root / "download").write_text(self.manifest)
        self.stub("bin-oras", """
            case "$1" in
              push)
                echo "$2" >ref
                while [[ "$1" != --export-manifest ]]; do shift; done
                cp upload "$2" ;;
              manifest) test "$2" = fetch && test "$3" = "$(cat ref)" && cat download ;;
              *) exit 1 ;;
            esac
        """)
        self.stub("gh", """
            if [[ "$*" == "api --method PATCH repos/example/toy/releases/42 --input "* ]]; then
              tee request <"$6"
            elif [[ "$*" == "api repos/example/toy/releases/tags/v1.2.3 --jq .draft" ]]; then
              echo false
            else
              exit 1
            fi
        """)

    def stub(self, name, script):
        path = self.root / name
        path.write_text("#!/bin/bash\nset -eu\n" + textwrap.dedent(script))
        path.chmod(0o755)

    def push(self):
        run_step("Publish and verify the identical component layer", self.root, ASSET="toy.wasm",
                 NAME="toy", VERSION="1.2.3", GITHUB_OUTPUT="outputs")
        return dict(line.split("=", 1) for line in (self.root / "outputs").read_text().splitlines())["image"]

    def test_format_lints_and_tests_run_only_in_ci(self):
        ci = (WORKFLOWS / "ci.yml").read_text()
        commands = [line.strip().removeprefix("run: ") for line in ci.splitlines()]
        for check in ("cargo fmt --all --check", "bash ../shared/ci/clippy.sh --workspace --all-targets",
                      'bash ../shared/ci/clippy.sh --package "$PKG" --lib --target wasm32-unknown-unknown',
                      "cargo test --locked --workspace --no-run", "cargo test --locked --workspace"):
            self.assertIn(check, commands)
        for command in ("cargo fmt", "clippy.sh", "cargo clippy", "cargo test",
                        "profile.dev.package", "DEKOPON_PROVIDER_COMPONENT"):
            self.assertNotIn(command, WORKFLOW)

    def test_now_tags_the_computed_commit(self):
        workflow = (WORKFLOWS / "release-from-main.yml").read_text()
        (self.root / "shared").symlink_to(ROOT)
        source = self.root / "source"
        source.mkdir()

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=source, text=True).strip()

        git("init", "-q", "-b", "main")
        (source / "Cargo.toml").write_text('[package]\nname = "dekopon-toy-provider"\nversion = "0.1.0"\n')
        git("add", "Cargo.toml")
        git("-c", "user.name=Toy", "-c", "user.email=toy@example.com", "commit", "-qm", "Begin")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.stub("gh", '[[ "$*" == "auth setup-git" ]]')
        self.stub("git", """
            if [[ "$1" == push ]]; then
              echo "$*" > "$RUNNER_TEMP/push"
            else
              exec "$REAL_GIT" "$@"
            fi
        """)
        env = dict(SHA=git("rev-parse", "HEAD"), VERSION="1.2.3", TAG_PREFIX="toy-v", VERSION_FILES="",
                   PUBLISH_COMMIT="now", GITHUB_REPOSITORY="dekopon-agents/dekopon-provider-toy",
                   REAL_GIT=shutil.which("git"))
        run_step("Make the release commit", self.root, workflow, source, **env)
        commit = json.loads((self.root / "release-preview.json").read_text())["commit"]
        self.assertNotEqual(commit, env["SHA"])
        run_step("Tag the commit and push the tag", self.root, workflow, source, **env)
        self.assertEqual(git("cat-file", "-t", "toy-v1.2.3"), "tag")
        self.assertEqual(git("rev-parse", "toy-v1.2.3^{}"), commit)
        self.assertEqual((self.root / "push").read_text().strip(), "push origin refs/tags/toy-v1.2.3")

    def test_release_notes_use_the_pushed_manifest_once(self):
        image = self.push()
        ref = "ghcr.io/dekopon-agents/provider-toy:1.2.3"
        self.assertEqual((self.root / "ref").read_text().strip(), ref)
        digest = hashlib.sha256(self.manifest.encode()).hexdigest()
        generated = "## What's Changed\n\n- Update the component\n"
        expected = f"## Container images\n\n- `{ref}@sha256:{digest}`\n\n{generated}"
        for body in (generated, expected, expected.replace(digest, "b" * 64)):
            with self.subTest(body=body):
                drafts = [{"id": 41, "draft": True}, {"id": 42, "draft": True, "body": body}]
                (self.root / "releases.json").write_text(json.dumps(drafts))
                run_step("Publish the release", self.root, IMAGE=image, RELEASE_ID="42", PRERELEASE="false",
                         GITHUB_REPOSITORY="example/toy", GITHUB_REF_NAME="v1.2.3")
                self.assertEqual(json.loads((self.root / "request").read_text()), {
                    "draft": False, "prerelease": False, "make_latest": "true", "body": expected,
                })

    def test_changed_manifest_with_the_same_layer_stops_publication(self):
        (self.root / "download").write_text(self.manifest + "\n")
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.push()
        self.assertIn("cmp:", error.exception.stderr)
        self.assertFalse((self.root / "outputs").exists())
