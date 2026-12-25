import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from ci.release_commit import release_commit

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
