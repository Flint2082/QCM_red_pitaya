#!/usr/bin/env python3
"""Build the files the web UI installs a release from: git bundles of the
release, and the latest.json that describes them.

    python tools/make_update_bundles.py                 # the newest release tag
    python tools/make_update_bundles.py v1.2.0 --out dist/updates
    python tools/make_update_bundles.py v1.2.0 --full   # also one with all history

The Pitaya has no internet, so the browser that shows its web UI carries the
update: it reads latest.json from GitHub Pages, fetches the bundle that fits the
box and sends it on (see src/domain/updater.py). The release workflow
(.github/workflows/update-bundles.yml) runs this script and publishes its output
there whenever a release is published. Run it by hand for a box that cannot
reach the release through a PC with internet: the .bundle files are what the
UI's INSTALL FROM FILE takes.

A bundle is the release commit plus every commit the box does not have yet.
Each one here starts from an earlier release (its "base"), which the box must
already have: that is what keeps it at tens of MB rather than the whole history
(over 200 MB, with the PCB files and analysis reports). One is made from each of
the --bases newest earlier releases, so a box a few releases behind still finds
one; the UI picks the newest base the box has. --full adds one with no base at
all, for a box that has none of them (a copy installed without git history).

Standard library only; needs git on PATH.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
GITHUB_REPO = "Flint2082/QCM_red_pitaya"
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
FORMAT = 1          # of latest.json; src/domain/updater.py checks it


def git(*args, binary=False) -> str:
    r = subprocess.run(["git", "-C", REPO, *args], capture_output=True)
    if r.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed:\n{r.stderr.decode(errors='replace').strip()}")
    return r.stdout if binary else r.stdout.decode().strip()


def release_tags() -> list:
    """The release tags (vX.Y.Z), oldest first."""
    tags = [t for t in git("tag", "--list", "v*").split() if RELEASE_TAG.match(t)]
    return sorted(tags, key=lambda t: tuple(int(x) for x in RELEASE_TAG.match(t).groups()))


def commit_of(ref: str) -> str:
    return git("rev-parse", "--verify", f"{ref}^{{commit}}")


def requirement_names(commit: str) -> list:
    """The package names in requirements.txt at that commit, as pip reads them."""
    try:
        text = git("show", f"{commit}:requirements.txt")
    except SystemExit:
        return []
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[\s\[<>=!~;@]", line, maxsplit=1)[0]
        if name:
            names.append(name)
    return names


def make_bundle(path: str, tag: str, base: str | None) -> dict:
    """A bundle holding tag and everything it needs that base does not have.
    --version=2: the Pitaya's git (2.34) reads it, as does any older one."""
    args = ["bundle", "create", "--version=2", "--quiet", path, f"refs/tags/{tag}"]
    if base:
        args.append(f"^{commit_of(base)}")
    git(*args)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return {"file": os.path.basename(path), "size": os.path.getsize(path), "sha256": h.hexdigest()}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tag", nargs="?", help="release tag (default: the newest vX.Y.Z)")
    ap.add_argument("--out", default=os.path.join(REPO, "dist", "updates"),
                    help="folder for latest.json and the bundles (default: dist/updates)")
    ap.add_argument("--bases", type=int, default=3,
                    help="how many earlier releases to make a bundle from (default 3)")
    ap.add_argument("--full", action="store_true",
                    help="also make a bundle with the whole history, which needs no base")
    ap.add_argument("--release-json",
                    help="`gh release view TAG --json name,body,publishedAt,url` output, for the notes")
    args = ap.parse_args()

    tags = release_tags()
    if not tags:
        sys.exit("No release tags (vX.Y.Z) in this repository")
    tag = args.tag or tags[-1]
    if not RELEASE_TAG.match(tag):
        sys.exit(f"{tag} is not a release tag (vX.Y.Z)")
    if tag not in tags:
        sys.exit(f"No tag {tag} here; fetch the tags first (git fetch --tags)")
    commit = commit_of(tag)
    os.makedirs(args.out, exist_ok=True)

    # Earlier releases that are part of this one's history, newest first: a
    # base the release does not contain would make a bundle that needs commits
    # from outside its history, which no box built from releases has.
    earlier = [t for t in reversed(tags[:tags.index(tag)])
               if subprocess.run(["git", "-C", REPO, "merge-base", "--is-ancestor", commit_of(t), commit]).returncode == 0]
    bundles = []
    for base in earlier[:max(args.bases, 0)]:
        info = make_bundle(os.path.join(args.out, f"qcm-{tag}-from-{base}.bundle"), tag, base)
        info.update(base=base, base_commit=commit_of(base))
        bundles.append(info)
        print(f"{info['file']}: {info['size'] / 1e6:.1f} MB")
    if args.full:
        info = make_bundle(os.path.join(args.out, f"qcm-{tag}-full.bundle"), tag, None)
        info.update(base=None, base_commit=None)
        print(f"{info['file']}: {info['size'] / 1e6:.1f} MB (whole history; not listed in latest.json)")

    release = {}
    if args.release_json:
        with open(args.release_json, encoding="utf-8") as f:
            release = json.load(f)
    notes = release.get("body")
    if notes is None:   # no GitHub release at hand: the annotated tag's message
        notes = git("tag", "--list", "--format=%(contents)", tag)
    manifest = {
        "format": FORMAT,
        "repo": GITHUB_REPO,
        "tag": tag,
        "commit": commit,
        "date": git("log", "-1", "--format=%cI", commit),
        "name": release.get("name") or tag,
        "published_at": release.get("publishedAt"),
        "url": release.get("url") or f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}",
        "notes": notes.strip(),
        "requirements": requirement_names(commit),
        # Newest base first: the box takes the first one it has.
        "bundles": bundles,
    }
    with open(os.path.join(args.out, "latest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"latest.json: {tag} ({commit[:7]}), {len(bundles)} bundle(s)"
          + ("" if bundles else " — no earlier release to start from; only INSTALL FROM FILE with --full works"))


if __name__ == "__main__":
    main()
