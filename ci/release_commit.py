#!/usr/bin/env python3
"""Make a provider's release commit from a commit on main, which it does not land on.

The commit sets the version in the manifest and in every lockfile that names the package, and
puts what is new since the last release into the changelog. The same inputs make the same commit.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

CHANGELOG = "CHANGELOG.md"
MAIN = "refs/remotes/origin/main"
VERSION = r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}"
VERSION_HEADING = re.compile(rf"(?m)^## (\[?){VERSION}\b")


def git(*args, **kwargs):
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE, text=True, **kwargs).stdout


def succeeds(*args):
    return subprocess.run(["git", *args], capture_output=True).returncode == 0


def previous_release(source):
    """The newest release: its version, its commit, and the commit on main it was made from."""
    tags = [tag for tag in git("tag", "--list", "v*").split() if re.fullmatch("v" + VERSION, tag)]
    for tag in sorted(tags, key=lambda tag: tuple(map(int, tag[1:].split("."))), reverse=True):
        commit, *parents = git("rev-list", "--parents", "-n1", tag).split()
        for base in [commit, *(parents if len(parents) == 1 else [])]:
            if succeeds("merge-base", "--is-ancestor", base, source):
                return tag[1:], commit, base
    raise ValueError(f"no earlier release of {source}")


def replace_version(text, table, version):
    pattern = rf'(?ms)(^\[{re.escape(table)}\]$(?:(?!^\[).)*?^version[ \t]*=[ \t]*")[^"]+'
    text, count = re.subn(pattern, lambda match: match[1] + version, text)
    if count != 1:
        raise ValueError(f"expected one version in [{table}], found {count}")
    return text


def set_version(package, version):
    tracked = [Path(name) for name in git("ls-files", "-z").split("\0")]
    manifests = {
        found["name"]: (path, found["version"])
        for path in tracked
        if path.name == "Cargo.toml" and (found := tomllib.loads(path.read_text()).get("package"))
    }
    manifest, declared = manifests[package]
    if isinstance(declared, str):
        packages, table = [package], "package"
    else:
        # A crate that inherits its version shares it with the others that do.
        packages = [name for name, (_, value) in manifests.items() if value == declared]
        manifest, table = Path("Cargo.toml"), "workspace.package"
    manifest.write_text(replace_version(manifest.read_text(), table, version))
    for path in tracked:
        if path.name == "Cargo.lock":
            pattern = rf'(?m)(^name = "(?:{"|".join(map(re.escape, packages))})"\nversion = ")[^"]+'
            path.write_text(re.sub(pattern, lambda match: match[1] + version, path.read_text()))


def changelog_entries(text):
    """Each entry of the changelog with the `### ` heading it is under. An indented line belongs to the one before."""
    entries, category = [], ""
    for line in text[text.find("\n## ") + 1:].splitlines():
        if line.startswith("#"):
            category = line if line.startswith("### ") else ""
        elif line[:1].strip():
            entries.append((category, line))
        elif line.strip() and entries:
            entries[-1] = (entries[-1][0], entries[-1][1] + "\n" + line)
    return entries


def new_entries(source, released, base):
    """What the changelog gained since the last release, and the title of each change that left it alone."""
    known = {entry for _, entry in changelog_entries(released)}
    grouped = {"": []}
    for category, entry in changelog_entries(Path(CHANGELOG).read_text()):
        if entry not in known:
            grouped.setdefault(category, []).append(entry)
    for commit in git("rev-list", "--first-parent", "--reverse", f"{base}..{source}").split():
        if succeeds("diff", "--quiet", f"{commit}^1", commit, "--", CHANGELOG):
            grouped[""].append("- " + git("show", "-s", "--format=%s", commit).strip())
    return grouped


def add_release(released, version, date, grouped):
    first = VERSION_HEADING.search(released)
    name = f"[{version}]" if first and first[1] else version
    section = f"## {name} - {date}\n"
    for category, entries in grouped.items():
        if entries:
            section += (f"\n{category}\n" if category else "") + "\n" + "\n".join(entries) + "\n"
    at = first.start() if first else len(released)
    return released[:at].rstrip("\n") + "\n\n" + section + ("\n" + released[at:] if first else ""), section


def release_commit(source, version, package):
    if not re.fullmatch(VERSION, version):
        raise ValueError(f"{version!r} is not a version, X.Y.Z")
    if not re.fullmatch("[0-9a-f]{40}", source) or not succeeds("merge-base", "--is-ancestor", source, MAIN):
        raise ValueError(f"{source!r} is not the full SHA of a commit on main")
    previous, released, base = previous_release(source)
    git("checkout", "--quiet", "--detach", source)
    set_version(package, version)
    section = ""
    seconds = git("show", "-s", "--format=%ct", source).strip()
    if Path(CHANGELOG).exists():
        date = datetime.datetime.fromtimestamp(int(seconds), datetime.timezone.utc).date()
        kept = git("ls-tree", "--name-only", released, "--", CHANGELOG)
        old = git("show", f"{released}:{CHANGELOG}") if kept else "# Changelog\n"
        text, section = add_release(old, version, date, new_entries(source, old, base))
        Path(CHANGELOG).write_text(text)
    git("add", "--update")
    env = dict(os.environ)
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "dekopon-release[bot]"
        env[f"GIT_{role}_EMAIL"] = "dekopon-release[bot]@users.noreply.github.com"
        env[f"GIT_{role}_DATE"] = f"{seconds} +0000"
    message = f"Release v{version} from {source}"
    commit = git("commit-tree", git("write-tree").strip(), "-p", source, "-m", message, env=env).strip()
    return {"version": version, "source": source, "commit": commit, "previous": previous, "changelog": section}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="the full SHA of a commit on main")
    parser.add_argument("version", help="X.Y.Z")
    parser.add_argument("package", help="the provider's Cargo package")
    parser.add_argument("--expect", default="", help="fail unless this is the commit made")
    args = parser.parse_args()
    try:
        release = release_commit(args.source, args.version, args.package)
        if args.expect not in ("", release["commit"]):
            raise ValueError(f"made {release['commit']}, not {args.expect}: publish the commit of a new preview")
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"error: {error}")
    print(json.dumps(release, indent=2))


if __name__ == "__main__":
    main()
