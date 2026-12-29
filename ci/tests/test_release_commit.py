import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from ci.release_commit import previous_release, release_commit

MANIFEST = """[workspace]

[package]
name = "dekopon-toy-provider"
version = "0.1.0"

[dependencies]
serde = { version = "1.0.0" }
"""
LOCK = """[[package]]
name = "serde"
version = "0.1.0"

[[package]]
name = "dekopon-toy-provider"
version = "0.1.0"
"""
CHANGELOG = """# Changelog

## [Unreleased]

## [0.1.0] - 2026-12-01

- The first word.
"""
WORKSPACE = """[workspace]
members = ["core", "toy"]

[workspace.package]
version = "0.1.0"
"""


class ReleaseCommit(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(scratch.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Someone")
        self.git("config", "user.email", "someone@example.com")
        self.git("commit", "-q", "--allow-empty", "-m", "Begin")

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()

    def land(self, title, files=()):
        self.git("checkout", "-q", "--force", "main")
        for name, text in dict(files).items():
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", title)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return self.git("rev-parse", "HEAD")

    def first(self):
        self.land("Prepare toy 0.1.0", {
            "Cargo.toml": MANIFEST, "Cargo.lock": LOCK, "tests/fixtures/Cargo.lock": LOCK, "CHANGELOG.md": CHANGELOG,
        })
        self.git("tag", "-a", "v0.1.0", "-m", "v0.1.0")

    def release(self, source, version):
        made = release_commit(source, version, "dekopon-toy-provider")
        self.git("tag", "-a", f"v{version}", "-m", f"v{version}", made["commit"])
        return made

    def show(self, made, path):
        return self.git("show", f"{made['commit']}:{path}")

    def test_release_lines_select_their_own_previous_tag(self):
        self.first()
        runner = self.land("Release runner")
        self.git("tag", "-a", "v1.2.0", "-m", "Runner")
        guest = self.land("Release guest")
        self.git("tag", "-a", "guest-v3.0.0", "-m", "Guest")
        source = self.land("Update both")
        self.assertEqual(previous_release(source), ("1.2.0", runner, runner))
        self.assertEqual(previous_release(source, "guest-v"), ("3.0.0", guest, guest))
        self.assertEqual(previous_release(source, "other-v"), ("", "", ""))
        made = release_commit(source, "3.1.0", "-", "guest-v")
        self.assertEqual((made["previous"], made["commit"], made["changelog"]), ("3.0.0", source, ""))
        with self.assertRaisesRegex(ValueError, "tag-only"):
            release_commit(source, "3.1.0", "-", "guest-v", ["openapi.yaml"])

    def test_extra_files_change_only_the_version_value(self):
        self.first()
        api = 'openapi: 3.1.0\r\ninfo:\r\n  version:  "0.1.0"  # was 0.1.0\r\n'
        source = self.land("Add API", {"openapi.yaml": api, "spec/chart.yaml": "version: 0.1.0"})
        files = ["openapi.yaml", "spec/chart.yaml"]
        made = release_commit(source, "1.2.3", "dekopon-toy-provider", version_files=files)

        def contents(path):
            return subprocess.check_output(["git", "show", f"{made['commit']}:{path}"])

        self.assertEqual(contents("openapi.yaml"), api.replace('"0.1.0"', '"1.2.3"').encode())
        self.assertEqual(contents("spec/chart.yaml"), b"version: 1.2.3")

    def test_custom_preview_and_publish(self):
        self.land("Begin runner", {"Cargo.toml": MANIFEST.replace("dekopon-toy-provider", "runner")})
        self.git("tag", "runner-v0.1.0")
        source = self.land("Add API", {"api.yaml": "version: 0.1.0\n"})
        script = Path(__file__).resolve().parents[1] / "release_commit.py"
        command = [sys.executable, "-B", script, source, "1.2.3", "runner", "--tag-prefix=runner-v"]
        preview = json.loads(subprocess.check_output([*command, "--version-files=api.yaml"]))
        self.assertIn('version = "1.2.3"', self.show(preview, "Cargo.toml"))
        self.assertEqual(self.show(preview, "api.yaml"), "version: 1.2.3")
        self.assertEqual(self.git("show", "-s", "--format=%s", preview["commit"]), f"Release runner-v1.2.3 from {source}")
        for expected in (preview["commit"], "now"):
            with self.subTest(expected=expected):
                self.git("checkout", "-q", "--force", "main")
                published = subprocess.check_output([*command, "--expect", expected, "--version-files=api.yaml"])
                self.assertEqual(json.loads(published), preview)
        self.git("checkout", "-q", "--force", "main")
        changed = subprocess.run([*command, "--expect", preview["commit"]], capture_output=True, text=True)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("publish the commit of a new preview", changed.stderr)

    def test_bad_version_files_are_named_before_writing(self):
        self.first()
        source = self.land("Add APIs", {
            "empty.yaml": "openapi: 3.1.0\n", "two.yaml": "version: 0.1.0\n  version: 0.1.1\n",
            "bad.yaml": "version: later\n",
        })
        files = ["empty.yaml", "two.yaml", "bad.yaml", "missing.yaml"]
        with self.assertRaises(ValueError) as error:
            release_commit(source, "1.2.3", "dekopon-toy-provider", version_files=files)
        for name, reason in zip(files, ["found 0", "found 2", "X.Y.Z", "tracked regular file"]):
            self.assertRegex(str(error.exception), f"{name}: .*{reason}")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_the_version_goes_into_the_manifest_and_every_lock_that_names_the_package(self):
        self.first()
        source = self.land("Add a word")
        made = self.release(source, "0.2.0")
        self.assertEqual(self.show(made, "Cargo.toml"), MANIFEST.replace("0.1.0", "0.2.0").strip())
        lock = LOCK.replace('provider"\nversion = "0.1.0"', 'provider"\nversion = "0.2.0"').strip()
        self.assertEqual(self.show(made, "Cargo.lock"), lock)
        self.assertEqual(self.show(made, "tests/fixtures/Cargo.lock"), lock)
        self.assertEqual(self.git("rev-parse", f"{made['commit']}^@"), source)

    def test_crates_that_share_the_workspace_version_move_together(self):
        inherits = '[package]\nname = "{}"\nversion.workspace = true\n'
        lock = '[[package]]\nname = "core"\nversion = "0.1.0"\n\n[[package]]\nname = "dekopon-toy-provider"\nversion = "0.1.0"\n'
        self.land("Prepare toy 0.1.0", {
            "Cargo.toml": WORKSPACE, "Cargo.lock": lock, "core/Cargo.toml": inherits.format("core"),
            "toy/Cargo.toml": inherits.format("dekopon-toy-provider"),
        })
        self.git("tag", "-a", "v0.1.0", "-m", "v0.1.0")
        made = self.release(self.land("Add a word"), "0.2.0")
        self.assertEqual(self.show(made, "Cargo.toml"), WORKSPACE.replace("0.1.0", "0.2.0").strip())
        self.assertEqual(self.show(made, "Cargo.lock"), lock.replace("0.1.0", "0.2.0").strip())

    def test_first_release_uses_requested_version_and_whole_history(self):
        self.land("Introduce toy", {
            "Cargo.toml": MANIFEST,
            "CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n### Added\n\n- The first word.\n",
        })
        source = self.land("Speak up", {"src/lib.rs": ""})
        made = self.release(source, "1.2.3")
        self.assertEqual(made["previous"], "")
        self.assertEqual(self.show(made, "Cargo.toml"), MANIFEST.replace("0.1.0", "1.2.3").strip())
        date = self.git("show", "-s", "--format=%cs", made["commit"])
        self.assertEqual(self.show(made, "CHANGELOG.md"), (
            f"# Changelog\n\n## 1.2.3 - {date}\n\n- Begin\n- Speak up\n\n### Added\n\n- The first word."
        ))
        following = self.release(self.land("Speak softly"), "1.2.4")
        self.assertEqual(following["changelog"].splitlines()[1:], ["", "- Speak softly"])

    def test_each_release_lists_only_what_came_since_the_last_though_main_never_empties_its_list(self):
        self.first()
        log = CHANGELOG.replace("[Unreleased]\n", "[Unreleased]\n\n- A second word,\n  in two lines.\n")
        second = self.release(self.land("Add a word", {"CHANGELOG.md": log}), "0.2.0")
        log = log.replace("in two lines.\n", "in two lines.\n\n### Fixed\n\n- The first word.\n- A third word.\n")
        self.land("Fix a word", {"CHANGELOG.md": log})
        third = self.release(self.land("Speak up (#7)", {"src/lib.rs": ""}), "0.3.0")
        self.assertIn("] - ", second["changelog"].splitlines()[0])
        self.assertEqual(second["changelog"].splitlines()[1:], ["", "- A second word,", "  in two lines."])
        self.assertEqual(
            third["changelog"].splitlines()[1:], ["", "- Speak up (#7)", "", "### Fixed", "", "- A third word."],
        )
        expected = f"# Changelog\n\n## [Unreleased]\n\n{third['changelog']}\n{second['changelog']}\n"
        self.assertEqual(self.show(third, "CHANGELOG.md") + "\n", expected + CHANGELOG[CHANGELOG.index("## [0.1.0]"):])

    def test_a_publish_makes_the_commit_its_preview_showed(self):
        self.first()
        source = self.land("Add a word")
        preview = release_commit(source, "0.2.0", "dekopon-toy-provider")
        self.git("checkout", "-q", "--force", "main")
        self.assertEqual(release_commit(source, "0.2.0", "dekopon-toy-provider"), preview)

    def test_a_commit_off_main_is_refused(self):
        self.first()
        off = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "Elsewhere")
        with self.assertRaisesRegex(ValueError, "not the full SHA of a commit on main"):
            release_commit(off, "0.2.0", "dekopon-toy-provider")


if __name__ == "__main__":
    unittest.main()
