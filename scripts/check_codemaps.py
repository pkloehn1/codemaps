#!/usr/bin/env python3
"""Check a repository's docs/CODEMAPS against its tree. Reads only; writes nothing.

Dead paths (exit 1): a backticked repository path in docs/CODEMAPS/*.md that git does not track.
Stale (advisory, exit 0; --strict exits 1): files added, deleted or renamed since the maps' last commit
that match a `globs` block in this plugin's stack modules.

Usage: check_codemaps.py [--strict] [repository]      check_codemaps.py --self-test
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath

MAPS = "docs/CODEMAPS"
MODULES = Path(__file__).resolve().parent.parent / "skills" / "codemaps" / "modules"
GIT_TIMEOUT = 30


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def glob_re(glob: str) -> re.Pattern[str]:
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def module_globs() -> dict[str, list[re.Pattern[str]]]:
    found = {}
    for f in sorted(MODULES.glob("*.md")):
        if f.stem == "TEMPLATE":
            continue
        m = re.search(r"^```globs\n(.*?)^```", f.read_text(encoding="utf-8"), re.S | re.M)
        found[f.stem] = [glob_re(g.strip()) for g in (m.group(1).splitlines() if m else []) if g.strip()]
    return found


def looks_like_path(t: str, exts: set[str]) -> bool:
    """A slash, or an extension some tracked file has; not a URL, command, glob, placeholder, absolute path or option."""
    if re.search(r"\s|[*?\[\]{}<>$|;&=\\:@]", t) or t.startswith(("/", "-", "~", "#")):
        return False
    if "/" in t:
        return True
    m = re.search(r"\.([A-Za-z][A-Za-z0-9]{0,3})\Z", t)
    return m is not None and m.group(1).lower() in exts


def tracked_dirs(tracked: set[str]) -> set[str]:
    # PurePosixPath: git paths use "/", and Path would yield backslashes on Windows.
    return {str(x) for t in tracked for x in PurePosixPath(t).parents} - {"."}


def dead_paths(repo: Path) -> list[str]:
    tracked = set(git(repo, "ls-files", "-z").split("\0")) - {""}
    dirs = tracked_dirs(tracked)
    exts = {PurePosixPath(t).suffix[1:].lower() for t in tracked}
    names = {t.rsplit("/", 1)[-1] for t in tracked}
    bad = []
    for f in sorted((repo / MAPS).glob("*.md")):
        fenced = False
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                fenced = not fenced
            if fenced:
                continue
            for tok in re.findall(r"`([^`]+)`", line):
                if not looks_like_path(tok, exts):
                    continue
                p = tok.removeprefix("./")
                ok = p.rstrip("/") in dirs if p.endswith("/") else p in tracked or p in dirs or ("/" not in p and p in names)
                if not ok:
                    bad.append(f"{f.relative_to(repo).as_posix()}:{n}: `{tok}` is not in git ls-files")
    return bad


def stale(repo: Path) -> list[str]:
    last = git(repo, "log", "-1", "--format=%H", "--", MAPS).strip()
    if not last:
        return []
    mods = module_globs()
    hits = []
    for row in git(repo, "diff", "--name-status", "--diff-filter=ADR", f"{last}..HEAD").splitlines():
        status, *paths = row.split("\t")
        for mod, pats in mods.items():
            if any(p.match(x) for p in pats for x in paths):
                hits.append(f"{status[0]} {' -> '.join(paths)} ({mod})")
                break
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("repo", nargs="?", default=".", help="repository to check (default: current directory)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when the stale check reports files")
    ap.add_argument("--self-test", action="store_true", help="run the built-in tests and exit")
    a = ap.parse_args(argv)
    if a.self_test:
        return 0 if unittest.main(argv=[sys.argv[0]], module=__name__, exit=False).result.wasSuccessful() else 1
    repo = Path(a.repo)
    try:
        if not (repo / MAPS).is_dir():
            print(f"no {MAPS} in {repo}; nothing to check")
            return 0
        dead, old = dead_paths(repo), stale(repo)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for d in dead:
        print(f"dead path: {d}")
    if old:
        print(f"stale: {len(old)} file(s) added, deleted or renamed since the maps' last commit:")
        for s in old:
            print(f"  {s}")
    if not dead and not old:
        print("codemaps: no dead paths, nothing stale")
    return 1 if dead or (old and a.strict) else 0


class SelfTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        # A hermetic git environment: the host's global and system config (hooks, signing) stay out of the fixture.
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.invalid"]):
            git(self.repo, *args)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, text: str = "x\n") -> None:
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def commit(self, msg: str) -> None:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)

    def run_check(self, *extra: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([*extra, str(self.repo)])
        return rc, buf.getvalue()

    def test_dead_path_reported(self) -> None:
        self.write("src/a.py")
        self.write(f"{MAPS}/INDEX.md", "# I\n\nSee `src/a.py` and `src/gone.py`.\n")
        self.commit("init")
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("docs/CODEMAPS/INDEX.md:3: `src/gone.py`", out)
        self.assertNotIn("src/a.py`", out)

    def test_role_added_after_maps_is_stale(self) -> None:
        self.write("roles/x/tasks/main.yml")
        self.write(f"{MAPS}/INDEX.md", "`roles/x/tasks/main.yml`\n")
        self.commit("maps")
        self.write("roles/y/tasks/main.yml")
        self.commit("add role")
        rc, out = self.run_check()
        self.assertEqual(rc, 0)
        self.assertIn("A roles/y/tasks/main.yml (ansible)", out)
        self.assertEqual(self.run_check("--strict")[0], 1)

    def test_clean_repository_passes(self) -> None:
        self.write("roles/x/tasks/main.yml")
        self.write(f"{MAPS}/INDEX.md", "`roles/x/tasks/main.yml`, `roles/`, `git ls-files`, `https://e.example/a.b`, `*.yml`\n")
        self.commit("maps")
        self.assertEqual(self.run_check("--strict"), (0, "codemaps: no dead paths, nothing stale\n"))

    def test_dirs_use_forward_slashes(self) -> None:
        self.assertEqual(tracked_dirs({"roles/x/tasks/main.yml"}), {"roles", "roles/x", "roles/x/tasks"})

    def test_only_tracked_extensions_count_as_paths(self) -> None:
        self.write("a.md")
        self.write(f"{MAPS}/INDEX.md", "`os.path` `example.com` `a.md` `missing.md`\n")
        self.commit("maps")
        rc, out = self.run_check()
        self.assertEqual(rc, 1)
        self.assertIn("`missing.md`", out)
        for ok in ("`os.path`", "`example.com`", "`a.md`"):
            self.assertNotIn(ok, out)

    def test_no_maps_exits_zero(self) -> None:
        self.write("a.txt")
        self.commit("init")
        rc, out = self.run_check()
        self.assertEqual(rc, 0)
        self.assertIn("nothing to check", out)

    def test_every_module_ships_globs(self) -> None:
        mods = module_globs()
        self.assertEqual(len(mods), len(list(MODULES.glob("*.md"))) - 1)
        self.assertTrue(all(mods.values()))


if __name__ == "__main__":
    sys.exit(main())
