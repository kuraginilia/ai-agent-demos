"""Local pre-publication scan. Reports paths/rules only, never matched secret values."""

import json
from pathlib import Path
import re
import subprocess
import sys
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "OpenAI-like key": re.compile(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}"),
    "Google API key": re.compile(r"AIza[A-Za-z0-9_-]{35}"),
    "GitHub token": re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "Private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "Database credentials": re.compile(r"postgres(?:ql)?(?:\+psycopg)?://[^\s:'\"]+:[^\s@'\"]{12,}@"),
}
# Explicit synthetic fixture used by the raw-log redaction test; not a usable credential.
DUMMY = "sk-test-do-not-write-this-secret"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)


def main():
    known = set()
    for path in ROOT.glob(".env*"):
        if path.name == ".env.example":
            continue
        for name, value in dotenv_values(path).items():
            if (
                value
                and len(value) >= 12
                and any(part in name.upper() for part in ("KEY", "SECRET", "TOKEN"))
            ):
                known.add(value)
    findings, synthetic = [], 0

    def scan(label, raw):
        nonlocal synthetic
        text = raw.decode("utf-8", errors="replace")
        if any(value in text for value in known):
            findings.append({"path": label, "rule": "Exact local secret"})
        for rule, pattern in PATTERNS.items():
            for match in pattern.finditer(text):
                if match.group() == DUMMY and (
                    "test_openai_niche.py" in label or "security_check.py" in label
                ):
                    synthetic += 1
                    continue
                findings.append({"path": label, "line": text[: match.start()].count("\n") + 1, "rule": rule})

    candidates = [
        p
        for p in git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")
        if p
    ]
    for name in candidates:
        path = ROOT / name
        if path.is_file():
            scan(name, path.read_bytes())
    private_logs = set((ROOT / "work/niche-raw").glob("*.json"))
    private_logs.update((ROOT / "work").glob("*.json"))
    private_logs.update((ROOT / "work").glob("*.log"))
    for path in sorted(private_logs):
        scan(str(path.relative_to(ROOT)), path.read_bytes())
    commits = git("rev-list", "--all").decode().splitlines()
    objects = git("rev-list", "--objects", "--all").decode().splitlines()
    blobs = 0
    for row in objects:
        oid, _, path = row.partition(" ")
        if git("cat-file", "-t", oid).strip() == b"blob":
            blobs += 1
            scan(f"history:{path}", git("cat-file", "blob", oid))
    expected_ignored = [
        ".env",
        ".env.production.local",
        "data/example.db",
        "test.db",
        "test.log",
        ".venv/example",
        ".cache/example",
        "work/niche-raw/example-research.json",
    ]
    ignored = {}
    for path in expected_ignored:
        ignored[path] = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0
    print(
        json.dumps(
            {
                "candidate_files": len(candidates),
                "private_log_files": len(private_logs),
                "history_commits": len(commits),
                "history_blobs": blobs,
                "synthetic_test_matches": synthetic,
                "ignored": ignored,
                "findings": findings,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if findings or not all(ignored.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
