#!/usr/bin/env python3
"""Fail when a tracked text file contains a word whose sha256 is in PRIVATE_DIGESTS.

The list stores digests only, so the private terms themselves never appear in this public repository.
Words are lowercase [a-z0-9-]+ runs; each run is checked whole and by its hyphen-separated parts.
To add a term, store sha256 of its lowercase form: python -c "import hashlib; print(hashlib.sha256(b'term').hexdigest())"

Usage: check_private_terms.py [repository]      check_private_terms.py --self-test
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

PRIVATE_DIGESTS = frozenset({
    "9c476c9ae62fe350fb124bced0adb1413ab9664aa72686e2b3b314b8e39fed50",
})
WORD = re.compile(r"[a-z0-9-]+")


def digest(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def hits(text: str, digests: frozenset[str]) -> bool:
    for run in WORD.findall(text.lower()):
        if any(digest(w) in digests for w in (run, *run.split("-"))):
            return True
    return False


def scan(repo: Path) -> list[str]:
    r = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, timeout=30, check=False)
    if r.returncode:  # a failing git must not read as "no match"
        raise RuntimeError(f"git ls-files failed: {r.stderr.decode(errors='replace').strip()}")
    found = []
    for name in filter(None, r.stdout.decode().split("\0")):
        data = (repo / name).read_bytes()
        if b"\0" not in data and hits(data.decode("utf-8", errors="replace"), PRIVATE_DIGESTS):
            found.append(name)
    return found


def self_test() -> int:
    d = frozenset({digest("dummyterm")})
    assert hits("a DummyTerm b", d) and hits("x-dummyterm-y", d) and hits("dummyterm_x", d)
    assert not hits("dummy term, dummyterms", d) and not hits("", d)
    assert all(len(x) == 64 and x == x.lower() for x in PRIVATE_DIGESTS)
    print("check_private_terms: self-test ok")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--self-test"]:
        return self_test()
    try:
        found = scan(Path(argv[0] if argv else "."))
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for f in found:
        print(f"private term in tracked file: {f}")
    print("FAIL" if found else "OK: no private term in tracked files")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
