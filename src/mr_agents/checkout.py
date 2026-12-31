"""The merge request as git sees it: the checkout of a CI job. Needs no token."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from .models import FileDiff

MAX_DOC_BYTES = 500_000  # one Markdown file
MAX_DOCS_BYTES = 5_000_000  # all Markdown files
# Attributes are read from an empty tree, so that a .gitattributes in the merge request cannot
# hide a file from the diff.
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class CheckoutError(Exception):
    """git failed, usually because a commit is missing from a shallow clone."""


def diffs(root: Path, base: str, head: str) -> tuple[FileDiff, ...]:
    """What the merge request changes, one entry per file."""
    options = ("-M", "--no-color", "--no-ext-diff", "--no-textconv", "--end-of-options", base, head)
    fields = _git(root, "diff", "--name-status", "-z", *options).split("\0")
    paths = []
    while fields and fields[0]:
        renamed = fields[0][0] in "RC"  # status, old path, new path
        paths.append(fields[2] if renamed else fields[1])
        fields = fields[3 if renamed else 2 :]
    # Inside a hunk every line starts with a space, a sign or a backslash: no false start.
    patches = f"\n{_git(root, 'diff', *options)}".split("\ndiff --git ")[1:]
    if len(patches) != len(paths):
        raise CheckoutError(f"git listed {len(paths)} files but {len(patches)} diffs")
    return tuple(FileDiff(p, _hunks(patch)) for p, patch in zip(paths, patches, strict=True))


def _hunks(patch: str) -> str:
    """Without the header. Empty for a binary file or a rename without a change."""
    _, start, rest = patch.partition("\n@@ ")
    return f"@@ {rest}".rstrip("\n") + "\n" if start else ""


def markdown_files(root: Path) -> dict[str, str]:
    """Every tracked *.md file. Links are skipped: they could point out of the checkout."""
    docs: dict[str, str] = {}
    read = 0
    for path in _git(root, "ls-files", "-z", "--", ":(icase)*.md").split("\0"):
        if not path:
            continue
        try:
            info = os.lstat(root / path)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if info.st_size > MAX_DOC_BYTES or read + info.st_size > MAX_DOCS_BYTES:
            print(f"skipping {path!r}: over the document size cap", flush=True)
            continue
        docs[path] = (root / path).read_text(encoding="utf-8", errors="replace")
        read += info.st_size
    return docs


def _git(root: Path, *args: str) -> str:
    # The checkout belongs to another user than the job, which git refuses unless told.
    command = ["git", "-c", "safe.directory=*", f"--attr-source={_EMPTY_TREE}", *args]
    result = subprocess.run(command, cwd=root, capture_output=True, check=False)
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        raise CheckoutError(f"git {args[0]}: {message[:300]}")
    return result.stdout.decode(errors="replace")
