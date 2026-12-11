"""Installing a release on a Pitaya that has no internet: the browser showing
the web UI carries it.

The PC that shows the UI usually does have internet. The page reads the update
channel, latest.json on GitHub Pages (MANIFEST_URL), which lists the newest
release and git bundles of it (tools/make_update_bundles.py; published by
.github/workflows/update-bundles.yml). It asks this module which bundle fits
(check), downloads that one and posts it here (stage), and on the operator's
word the release is merged into the checkout (install) and the service
restarted onto it. INSTALL FROM FILE posts a bundle the operator brought along,
for a PC without internet.

An update is a `git pull` whose transport is the browser, so everything that
reads the checkout keeps working: version.py names the release, RESTART NEEDED
and the run logs' commit stay right, and SSH deploys carry on as before. The
release is merged, as a pull on this box always has been: its clone has
commits of its own (crystal profiles) and has long diverged from GitHub.

Safety:
- git checks every object of the bundle; the one-click path also checks the
  download's SHA-256 and that its tag is the commit latest.json names.
- Nothing is installed while a run is logged or anything else is in progress
  (the server's _update_blocker), nor over uncommitted firmware changes, local
  edits the merge would overwrite, or untracked files in its way.
- A release that adds a Python package this box lacks is refused: the
  Pitaya cannot fetch one (src/README.md, Without internet).
- The restart is done by update_watch.py, started outside the service, which
  goes back to the previous commit if the new code does not come up. The
  operator can also go back from the UI (rollback) as long as nothing else has
  been deployed since.
"""

import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

from domain import atomic_file
from domain.version import FIRMWARE_PATHS, REPO_DIR, describe

# Where the UI reads the update channel. QCM_UPDATE_MANIFEST_URL points a fork,
# or a test, elsewhere.
MANIFEST_URL = os.environ.get("QCM_UPDATE_MANIFEST_URL",
                              "https://flint2082.github.io/QCM_red_pitaya/updates/latest.json")
MANIFEST_FORMAT = 1       # of latest.json, as tools/make_update_bundles.py writes it
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SHA1 = re.compile(r"^[0-9a-f]{40}$")
BUNDLE_FILE = re.compile(r"^[A-Za-z0-9._-]+\.bundle$")
MAX_BUNDLE_BYTES = 1 << 30
# git fetch and merge on the Pitaya's ARM core: index-pack of a few tens of MB
# takes tens of seconds; a timeout is a hang, not a slow box.
GIT_TIMEOUT_S = 600
MERGE_IDENTITY = ("-c", "user.name=QCM web UI", "-c", f"user.email=qcm@{socket.gethostname()}")
# No automatic gc in the middle of an install: on this CPU it takes minutes.
NO_GC = ("-c", "gc.auto=0", "-c", "maintenance.auto=false")

# The restart helper, as the running code has it (see update_watch.py): read
# now, because an install replaces the file on disk before the helper starts.
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_watch.py"), encoding="utf-8") as _f:
        _WATCH_SOURCE = _f.read()
except OSError:
    _WATCH_SOURCE = None


def _sync():
    """Flush the write cache, so a power cut cannot leave git's new objects
    zero-filled, as one in the middle of a pull on this box once did. Linux
    only; Windows (a test on the PC) has no os.sync."""
    if hasattr(os, "sync"):
        os.sync()


class UpdateError(Exception):
    """Why an update cannot go ahead, in words for the operator."""


def _semver(tag: str) -> tuple:
    m = RELEASE_TAG.match(tag)
    return tuple(int(x) for x in m.groups()) if m else (-1,)


def missing_packages(names) -> list:
    """The requirements not installed for the Python running the server."""
    missing = []
    for name in names:
        try:
            importlib.metadata.distribution(str(name))
        except importlib.metadata.PackageNotFoundError:
            missing.append(str(name))
        except Exception:
            pass   # a malformed name: not worth refusing an update over
    return missing


def _requirement_names(text: str) -> list:
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[\s\[<>=!~;@]", line, maxsplit=1)[0]
        if name:
            names.append(name)
    return names


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _service_name() -> str:
    """The systemd unit this process runs in (qcm.service -> "qcm")."""
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as f:
            for line in f:
                last = line.strip().rsplit("/", 1)[-1]
                if last.endswith(".service"):
                    return last[:-len(".service")]
    except OSError:
        pass
    return "qcm"


class Updater:
    def __init__(self, repo_dir: str = REPO_DIR, port: int = 8000):
        self.repo = repo_dir
        self.port = port
        # One update operation at a time; held across a whole upload.
        self.lock = threading.Lock()
        self._staged: dict | None = None
        git_dir = self._out("rev-parse", "--absolute-git-dir")
        self.dir = os.path.join(git_dir, "qcm-update") if git_dir else None
        self.state_path = os.path.join(self.dir, "state.json") if self.dir else None

    # ---- git ----

    def _run(self, *args, timeout: float = 60) -> subprocess.CompletedProcess:
        env = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0")
        try:
            return subprocess.run(["git", "--no-optional-locks", "-C", self.repo, *args],
                                  capture_output=True, text=True, timeout=timeout, env=env)
        except (OSError, subprocess.SubprocessError) as e:
            return subprocess.CompletedProcess(args, 255, "", str(e))

    def _out(self, *args, timeout: float = 60) -> str | None:
        r = self._run(*args, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else None

    def _head(self) -> str | None:
        return self._out("rev-parse", "HEAD")

    def _has_commit(self, sha) -> bool:
        return bool(isinstance(sha, str) and SHA1.match(sha)
                    and self._run("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0)

    def _is_ancestor(self, a: str, b: str) -> bool:
        return self._run("merge-base", "--is-ancestor", a, b).returncode == 0

    def _missing_new_packages(self, names) -> list:
        """Packages a release needs that this box lacks. Only those that the
        running version does not list already: one it lists and lacks is
        evidently not needed, since the box runs."""
        have = {_norm(n) for n in _requirement_names(self._out("show", "HEAD:requirements.txt") or "")}
        return missing_packages([n for n in names if _norm(str(n)) not in have])

    # ---- state ----

    def supported(self) -> str | None:
        """Why this box cannot update itself, or None."""
        if shutil.which("git") is None:
            return "git is not installed on the Pitaya"
        if self.dir is None or self._head() is None:
            return "the software was not installed as a git checkout; update it by hand (src/README.md)"
        return None

    def _state(self) -> dict:
        if not self.state_path:
            return {}
        try:
            with open(self.state_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_state(self, state: dict):
        atomic_file.write_json(self.state_path, state)

    def can_restart(self) -> bool:
        """Whether the service can be restarted from here: it runs under
        systemd (which sets INVOCATION_ID) and systemd-run is there."""
        return bool(os.environ.get("INVOCATION_ID")) and shutil.which("systemd-run") is not None

    def rollback_target(self) -> dict | None:
        """The commit an install or rollback came from, while it can still be
        gone back to: the checkout is where that left it. After a later deploy
        or pull, going back would undo that as well, so it is not offered."""
        st = self._state()
        to = st.get("from_commit")
        if st.get("action") != "install" or not st.get("head") or self._head() != st["head"]:
            return None
        if not self._has_commit(to):
            return None
        return {"to_commit": to, "to_version": st.get("from_version") or to[:7],
                "from_version": st.get("tag")}

    def status(self) -> dict:
        reason = self.supported()
        out = {"supported": reason is None, "reason": reason, "manifest_url": MANIFEST_URL,
               "can_restart": self.can_restart()}
        if reason is None:
            head = self._head()
            out.update(head=head, head_version=describe(head, self.repo),
                       last=self._state() or None, rollback=self.rollback_target())
        return out

    # ---- which update fits ----

    def check(self, manifest) -> dict:
        """What the update channel's latest.json means for this box: state is
        up_to_date, available (with the bundle to fetch) or no_base (none of
        the bundles starts from a commit this box has)."""
        reason = self.supported()
        if reason:
            return {"state": "unsupported", "reason": reason}
        if not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT:
            return {"state": "unreadable",
                    "reason": "the update channel has a format this software does not read; "
                              "update from a file, or by hand"}
        tag, commit = manifest.get("tag"), manifest.get("commit")
        if not (isinstance(tag, str) and RELEASE_TAG.match(tag) and isinstance(commit, str) and SHA1.match(commit)):
            return {"state": "unreadable", "reason": "latest.json names no release"}
        out = {"tag": tag, "commit": commit, "head_version": describe(self._head(), self.repo)}
        if self._has_commit(commit) and self._is_ancestor(commit, "HEAD"):
            out["state"] = "up_to_date"
            return out
        bundle = None
        for b in manifest.get("bundles") or []:
            if (isinstance(b, dict) and BUNDLE_FILE.match(str(b.get("file", "")))
                    and self._has_commit(b.get("base_commit"))):
                bundle = {k: b.get(k) for k in ("file", "size", "sha256", "base")}
                break
        out["state"] = "available" if bundle else "no_base"
        out["bundle"] = bundle
        out["missing_packages"] = self._missing_new_packages(manifest.get("requirements") or [])
        return out

    # ---- receive and check a bundle ----

    def incoming_path(self, size: int) -> str:
        """Where an upload of size bytes is written, after checking it fits."""
        if size > MAX_BUNDLE_BYTES:
            raise UpdateError(f"The file is {size / 1e6:.0f} MB; an update bundle is far smaller")
        os.makedirs(self.dir, exist_ok=True)
        free = shutil.disk_usage(self.dir).free
        # The bundle, then the pack git makes from it, and room to spare.
        need = 3 * size + (64 << 20)
        if free < need:
            raise UpdateError(f"Not enough room on the SD card: {need / 1e6:.0f} MB needed, "
                              f"{free / 1e6:.0f} MB free")
        return os.path.join(self.dir, "incoming.bundle")

    def stage(self, path: str, sha256: str, expected_sha256: str = "", expected_tag: str = "",
              expected_commit: str = "") -> dict:
        """Check a received bundle and fetch its release tag into the
        repository, which changes nothing that runs. What install will do is
        worked out here, so the UI can show it before the operator confirms."""
        try:
            if expected_sha256 and expected_sha256.lower() != sha256:
                raise UpdateError("The download is damaged: its SHA-256 is not the release's. Try again")
            r = self._run("bundle", "verify", path, timeout=GIT_TIMEOUT_S)
            if r.returncode != 0:
                err = (r.stderr or r.stdout).strip()
                if "prerequisite" in err or "requires" in err:
                    raise UpdateError("This Pitaya does not have the release the file starts from. Use a "
                                      "bundle from an older release, or a full one "
                                      "(tools/make_update_bundles.py --full)")
                raise UpdateError("Not a usable update file: " + (err.splitlines()[-1] if err else "git cannot read it"))
            heads = self._out("bundle", "list-heads", path, timeout=GIT_TIMEOUT_S) or ""
            tags = {}
            for line in heads.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].startswith("refs/tags/"):
                    name = parts[1][len("refs/tags/"):]
                    if RELEASE_TAG.match(name):
                        tags[name] = parts[0]
            if expected_tag:
                if expected_tag not in tags:
                    raise UpdateError(f"The file does not hold {expected_tag}")
                tag = expected_tag
            elif tags:
                tag = max(tags, key=_semver)
            else:
                raise UpdateError("The file holds no release (no vX.Y.Z tag)")
            r = self._run(*NO_GC, "fetch", "--no-tags", "--no-write-fetch-head", path,
                          f"refs/tags/{tag}:refs/tags/{tag}", timeout=GIT_TIMEOUT_S)
            if r.returncode != 0:
                err = (r.stderr or r.stdout).strip()
                if "clobber" in err or "rejected" in err:
                    raise UpdateError(f"This Pitaya already has a different {tag}; sort it out over SSH")
                raise UpdateError("git could not take the file: " + (err.splitlines()[-1] if err else "unknown error"))
            _sync()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        commit = self._out("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
        if not commit:
            raise UpdateError(f"{tag} did not arrive")
        if expected_commit and commit != expected_commit:
            raise UpdateError(f"The file's {tag} is commit {commit[:7]}, but the release is "
                              f"{expected_commit[:7]}")
        already = self._is_ancestor(commit, "HEAD")
        problems, warnings = ([], []) if already else self._preview(commit)
        self._staged = {"tag": tag, "commit": commit}
        return {"tag": tag, "commit": commit,
                "subject": self._out("log", "-1", "--format=%s", commit) or "",
                "date": self._out("log", "-1", "--format=%cI", commit),
                "head_version": describe(self._head(), self.repo),
                "already_installed": already, "problems": problems, "warnings": warnings}

    def _preview(self, commit: str) -> tuple:
        """(problems that stop the install, warnings for the operator)."""
        problems, warnings = [], []
        head = self._head()
        base = self._out("merge-base", head, commit)
        if not base:
            return [f"{commit[:7]} shares no history with what this Pitaya runs"], []
        changed = set((self._out("diff", "--name-only", base, commit) or "").splitlines())
        added = set((self._out("diff", "--name-only", "--diff-filter=A", base, commit) or "").splitlines())

        status = self._run("status", "--porcelain=v1", "-z", "--untracked-files=all")
        modified, untracked = set(), set()
        entries = status.stdout.split("\0") if status.returncode == 0 else []
        i = 0
        while i < len(entries):
            e = entries[i]
            i += 1
            if len(e) < 4:
                continue
            xy, p = e[:2], e[3:]
            if xy == "??":
                untracked.add(p)
            else:
                modified.add(p)
                if "R" in xy or "C" in xy:   # the next entry is where it came from
                    modified.add(entries[i])
                    i += 1
        fw = sorted(p for p in modified if any(p == d or p.startswith(d + "/") for d in FIRMWARE_PATHS))
        if fw:
            problems.append("The Pitaya has uncommitted changes to its software: " + ", ".join(fw[:5])
                            + (" …" if len(fw) > 5 else "") + ". Commit or undo them over SSH first")
        clash = sorted((modified & changed) - set(fw))
        if clash:
            problems.append("The update changes files that were edited on the Pitaya: " + ", ".join(clash[:5])
                            + (" …" if len(clash) > 5 else "") + ". Commit or move them aside over SSH first")
        blocked = sorted(untracked & added)
        if blocked:
            problems.append("The update adds files that already exist on the Pitaya, untracked: "
                            + ", ".join(blocked[:5]) + (" …" if len(blocked) > 5 else "")
                            + ". Move them aside over SSH first")
        conflicts = self._merge_conflicts(head, commit)
        if conflicts:
            problems.append("The update conflicts with the Pitaya's own commits in: " + ", ".join(conflicts[:5])
                            + (" …" if len(conflicts) > 5 else "") + ". Merge it by hand over SSH")
        req = self._out("show", f"{commit}:requirements.txt")
        missing = self._missing_new_packages(_requirement_names(req)) if req is not None else []
        if missing:
            problems.append("The update needs Python packages this Pitaya does not have: " + ", ".join(missing)
                            + ". Install them first (src/README.md, Without internet)")
        if any(p.startswith("deploy/") for p in changed):
            warnings.append("deploy/ changes: copy the new systemd files into place by hand "
                            "(src/README.md, Run on boot) and reboot")
        return problems, warnings

    def _merge_conflicts(self, head: str, commit: str) -> list | None:
        """Files a merge would conflict in, or None when this git cannot tell
        without merging (merge-tree --write-tree needs git 2.38; the Pitaya's
        2.34 finds out at install, and backs out)."""
        r = self._run("merge-tree", "--write-tree", "--name-only", "--no-messages", head, commit, timeout=GIT_TIMEOUT_S)
        if r.returncode == 0:
            return []
        if r.returncode != 1:
            return None
        lines = r.stdout.splitlines()[1:]
        return sorted({l for l in lines if l.strip()})

    # ---- install, go back, restart ----

    def install(self, commit: str) -> dict:
        """Merge the staged release into the checkout. Returns the new state."""
        st = self._staged
        if not st or st["commit"] != commit:
            raise UpdateError("Nothing is waiting to be installed for that commit; send the update again")
        if self._is_ancestor(commit, "HEAD"):
            raise UpdateError(f"{st['tag']} is already installed")
        problems, warnings = self._preview(commit)
        if problems:
            raise UpdateError(problems[0])
        before = self._head()
        from_version = describe(before, self.repo)
        r = self._run(*NO_GC, *MERGE_IDENTITY, "merge", "--no-edit", "-m",
                      f"Install {st['tag']} from the web UI", commit, timeout=GIT_TIMEOUT_S)
        if r.returncode != 0:
            conflicts = (self._out("diff", "--name-only", "--diff-filter=U") or "").split()
            git_dir = self._out("rev-parse", "--absolute-git-dir")
            if git_dir and os.path.exists(os.path.join(git_dir, "MERGE_HEAD")):
                self._run("merge", "--abort")
            _sync()
            if conflicts:
                raise UpdateError("The update conflicts with the Pitaya's own commits in "
                                  + ", ".join(conflicts[:5]) + "; nothing was changed. Merge it by hand over SSH")
            err = (r.stderr or r.stdout).strip()
            raise UpdateError("git refused the merge, nothing was changed: "
                              + (err.splitlines()[0] if err else "unknown error"))
        _sync()
        state = {"action": "install", "tag": st["tag"], "commit": commit, "from_commit": before,
                 "from_version": from_version, "head": self._head(), "time": time.time(),
                 "result": "installed", "warnings": warnings}
        self._save_state(state)
        self._staged = None
        return state

    def rollback(self) -> dict:
        """Put the checkout back where the last install found it."""
        target = self.rollback_target()
        if not target:
            raise UpdateError("There is no install to go back from: something else was deployed since, "
                              "or nothing was installed from the web UI")
        before = self._head()
        st = self._state()
        r = self._run("reset", "--keep", target["to_commit"], timeout=GIT_TIMEOUT_S)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip()
            raise UpdateError("git refused to go back, nothing was changed: "
                              + (err.splitlines()[0] if err else "unknown error"))
        _sync()
        state = {"action": "rollback", "tag": st.get("tag"), "commit": target["to_commit"],
                 "from_commit": before, "from_version": target["from_version"],
                 "to_version": target["to_version"], "head": self._head(), "time": time.time(),
                 "result": "rolled_back"}
        self._save_state(state)
        return state

    def restart(self, expect: str, rollback_to: str | None = None) -> str:
        """Restart the service onto commit expect, from a helper outside it
        that goes back to rollback_to if expect does not come up. "restarting",
        or "manual" where the service cannot be restarted from here (not under
        systemd: a PC test, or main.py run by hand)."""
        if not self.can_restart() or _WATCH_SOURCE is None:
            return "manual"
        watch = os.path.join(self.dir, "watch.py")
        atomic_file.write_text(watch, _WATCH_SOURCE)
        cmd = ["systemd-run", f"--unit=qcm-update-{int(time.time())}", "--collect", "--quiet",
               sys.executable, watch, "--repo", self.repo, "--state", self.state_path,
               "--expect", expect, "--service", _service_name(), "--port", str(self.port)]
        if rollback_to:
            cmd += ["--rollback-to", rollback_to]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"[UPDATE] Could not start the restart helper: {e}")
            return "manual"
        if r.returncode != 0:
            print(f"[UPDATE] Could not start the restart helper: {r.stderr.strip()}")
            return "manual"
        return "restarting"
