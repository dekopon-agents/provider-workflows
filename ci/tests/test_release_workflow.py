import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import textwrap
import unittest


WORKFLOW = (Path(__file__).resolve().parents[2] / ".github/workflows/release.yml").read_text()


def run_step(name, directory, **env):
    step = WORKFLOW.split(f"- name: {name}\n", 1)[1].split("        run: |\n", 1)[1]
    script = textwrap.dedent(re.match(r"(?:          .*\n)+", step)[0])
    subprocess.run(["bash", "-c", script], cwd=directory, check=True, capture_output=True, text=True,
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
