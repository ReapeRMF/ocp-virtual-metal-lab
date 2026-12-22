"""Ensure zero do-not-publish.md violations appear anywhere in the repository."""

from __future__ import annotations

import re
from pathlib import Path

FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-192-168-ip", re.compile(r"\b192\.168\.\d+\.\d+\b")),
    ("redhat-work-id", re.compile(r"\bdstratfo\b", re.IGNORECASE)),
    ("redhat-email", re.compile(r"@redhat\.com\b", re.IGNORECASE)),
    ("personal-gmail", re.compile(r"@gmail\.com\b", re.IGNORECASE)),
    ("quay-robot-login", re.compile(r"\bmirror(pull|push)\b", re.IGNORECASE)),
    ("vault-id-path", re.compile(r"edge-vault-id|edge-vault\.pass", re.IGNORECASE)),
    ("firewalker-role", re.compile(r"\bfirewalker\b", re.IGNORECASE)),
    ("private-key-header", re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")),
]

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "generated", ".venv", "venv"}


def test_no_do_not_publish_violations(repo_root: Path) -> None:
    hits: list[str] = []
    for path in sorted(repo_root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.name == "test_public_hygiene.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(text):
                rel = path.relative_to(repo_root)
                hits.append(f"{rel}: [{label}] {match.group(0)!r}")
    assert not hits, "Public hygiene violations found:\n" + "\n".join(hits)


def test_commit_metadata_uses_noreply_and_is_clean(repo_root: Path) -> None:
    """N10: scan git history author/committer emails and messages too."""
    import shutil
    import subprocess

    import pytest

    if shutil.which("git") is None or not (repo_root / ".git").exists():
        pytest.skip("not a git checkout")
    res = subprocess.run(
        ["git", "-C", str(repo_root), "log", "--format=%an <%ae>%n%cn <%ce>%n%B"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    emails = [
        line for line in res.stdout.splitlines()
        if line.endswith(">") and "<" in line
    ]
    assert emails
    for line in emails:
        assert line.endswith("<ReapeRMF@users.noreply.github.com>"), line
    for label, pattern in FORBIDDEN_PATTERNS:
        assert not pattern.search(res.stdout), label
