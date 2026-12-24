"""Ensure zero do-not-publish policy violations appear anywhere in the repository.

Generic checks (private LAN addresses, real email domains, private key
headers) always run, in CI and locally.

Site-specific forbidden strings are deliberately NOT committed here, so the
public test code never repeats them. They are loaded at run time from:

* a local policy file: DO_NOT_PUBLISH_POLICY=/path/to/policy.md when set,
  otherwise /home/box/shared-docs/policies/do-not-publish.md when it exists;
* EXTRA_FORBIDDEN_PATTERNS: comma-separated literal strings or, when an
  entry starts with "re:", regular expressions.

Policy-file parsing (plain Markdown, no markup required):
* every inline code span (backticks), when the file uses them;
* vault-id / vault-password absolute paths, plus their basename;
* IP prefixes such as a.b.c. followed by x;
* single-word items in an identity declaration, e.g. "identity (NAME or the work email)";
* the two names in "logins NAME and NAME";
* the name in "The NAME STIG role".

Literals are matched case-insensitively as substrings. When neither source is
present, only the generic checks run.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

DEFAULT_POLICY = Path("/home/box/shared-docs/policies/do-not-publish.md")



_WORD = r"[A-Za-z][A-Za-z0-9_-]{2,}"


def policy_path() -> Path | None:
    override = os.environ.get("DO_NOT_PUBLISH_POLICY", "").strip()
    if override:
        path = Path(override)
        if not path.is_file():
            raise FileNotFoundError(f"DO_NOT_PUBLISH_POLICY={override!r} does not exist")
        return path
    return DEFAULT_POLICY if DEFAULT_POLICY.is_file() else None


def literals_from_policy(text: str) -> set[str]:
    found: set[str] = set()
    for span in re.findall(r"`([^`\n]+)`", text):
        span = span.strip()
        if span and " " not in span:
            found.add(span)
    for path in re.findall(r"(?<![\w.])/[A-Za-z0-9._/-]+[A-Za-z0-9_-]", text):
        # Only secret-bearing locations (vault id / password files), not doc paths.
        base = path.rsplit("/", 1)[-1]
        if "vault" in base:
            found.add(path)
            found.add(base)
    for prefix in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.(?=[xX]\b)", text):
        found.add(prefix)
    # Only identity declarations, e.g. "work identity (NAME or the work email)".
    for group in re.findall(r"identity\s*\(([^()]*)\)", text, re.IGNORECASE):
        for part in re.split(r"\bor\b|,|;", group):
            part = part.strip()
            if re.fullmatch(_WORD, part):
                found.add(part)
    for a, b in re.findall(rf"logins\s+({_WORD})\s+and\s+({_WORD})", text):
        found.update((a, b))
    for name in re.findall(rf"\bThe\s+({_WORD})\s+STIG\s+role", text):
        found.add(name)
    return found


def extra_patterns() -> tuple[list[str], list[re.Pattern[str]]]:
    literals: list[str] = []
    regexes: list[re.Pattern[str]] = []
    for item in os.environ.get("EXTRA_FORBIDDEN_PATTERNS", "").split(","):
        item = item.strip()
        if not item:
            continue
        if item.startswith("re:"):
            regexes.append(re.compile(item[3:], re.IGNORECASE))
        else:
            literals.append(item)
    return literals, regexes



FORBIDDEN_REGEXES: list[tuple[str, re.Pattern[str]]] = [
    ("private-192-168-ip", re.compile(r"\b192\.168\.\d+\.\d+\b")),
    ("redhat-email", re.compile(r"@redhat\.com\b", re.IGNORECASE)),
    ("personal-gmail", re.compile(r"@gmail\.com\b", re.IGNORECASE)),
    ("private-key-header", re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")),
]

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "generated", ".venv", "venv"}
SELF = {"test_public_hygiene.py"}


def load_forbidden() -> tuple[list[str], list[tuple[str, re.Pattern[str]]]]:
    literals: set[str] = set()
    path = policy_path()
    if path is not None:
        literals |= literals_from_policy(path.read_text(encoding="utf-8", errors="ignore"))
    extra_lits, extra_res = extra_patterns()
    literals.update(extra_lits)
    regexes = list(FORBIDDEN_REGEXES) + [(f"extra-regex-{i}", r) for i, r in enumerate(extra_res)]
    return sorted(literals, key=str.lower), regexes


def scan_text(text: str, literals: list[str], regexes: list[re.Pattern[str]]) -> list[str]:
    hits: list[str] = []
    lowered = text.lower()
    for lit in literals:
        if lit.lower() in lowered:
            hits.append(f"contains forbidden literal {lit!r}")
    for regex in regexes:
        if regex.search(text):
            hits.append(f"matches forbidden pattern {regex.pattern!r}")
    return hits


def test_policy_parser_extracts_site_strings(tmp_path: Path) -> None:
    """Parser check on a synthetic policy (fake values only)."""
    policy = tmp_path / "policy.md"
    policy.write_text(
        "4. Robot logins fakepull and fakepush (base64).\n"
        "5. Anything from /usr/local/sbin/lab-vault-id or /run/lab-vault.pass.\n"
        "7. Node addresses 10.77.3.x (edge_vars.yaml).\n"
        "9. Work identity (fakeuser1 or the work email).\n"
        "0. Note (David, Dec 9): keep my email addresses private (API or web).\n"
        "10. The fakerole STIG role.\n"
        "Source: /home/someone/docs/audit.md\n",
        encoding="utf-8",
    )
    lits = {s.lower() for s in literals_from_policy(policy.read_text(encoding="utf-8"))}
    for expected in (
        "fakepull", "fakepush", "/usr/local/sbin/lab-vault-id", "lab-vault.pass",
        "10.77.3.", "fakeuser1", "fakerole",
    ):
        assert expected in lits, (expected, sorted(lits))
    assert "audit.md" not in lits
    assert "edge_vars.yaml" not in lits
    assert "david" not in lits and "api" not in lits and "web" not in lits


def test_extra_forbidden_patterns_env(monkeypatch) -> None:
    monkeypatch.setenv("EXTRA_FORBIDDEN_PATTERNS", "fakelit, re:fake[0-9]+pat")
    lits, regexes = extra_patterns()
    assert lits == ["fakelit"]
    assert scan_text("xx FAKELIT yy", lits, []) == ["contains forbidden literal 'fakelit'"]
    assert scan_text("fake42pat", [], regexes)


def test_no_do_not_publish_violations(repo_root: Path) -> None:
    literals, regexes = load_forbidden()
    hits: list[str] = []
    for path in sorted(repo_root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.name in SELF:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(repo_root)
        lowered = text.lower()
        for lit in literals:
            if lit.lower() in lowered:
                hits.append(f"{rel}: [policy-literal] {lit!r}")
        for label, pattern in regexes:
            for match in pattern.finditer(text):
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
    literals, regexes = load_forbidden()
    for label, pattern in regexes:
        assert not pattern.search(res.stdout), label
    lowered = res.stdout.lower()
    for lit in literals:
        assert lit.lower() not in lowered, "commit metadata contains a forbidden literal"
