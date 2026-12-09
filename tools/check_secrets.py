#!/usr/bin/env python3
"""AVera pre-push & CI secret / purity scanner (Golden Rule 8).

Two operating modes:
  1. Git pre-push hook (default, reads ref specs from stdin): scans added files/lines in pushed commits.
  2. CI / full-tree scan (`--all`): scans all tracked files in the repository.

Exit code 0 = clean, 1 = violation found.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

BANNED_PATHS = [
    r"(^|/)\.env($|\.(?!example$))",
    r"\.local\.(json|yaml|yml)$",
    r"BuildConfig\.ets$",
    r"\.(p12|pem|jks|p7b|key)$",
    r"\.115cookie$",
    r"qr115\.png$",
    r"(^|/)secrets/",
    r"(^|/)\.sign/",
    r"\.(db|sqlite|sqlite3)(-wal|-shm)?$",
    r"(^|/)asr_models/",
]

BANNED_CONTENT = [
    (
        re.compile(
            r'(?i)["\']?(api[_-]?key|api[_-]?token|access[_-]?token|secret[_-]?key|password|passwd)["\']?\s*[:=]\s*["\'](?!<|\$\{|changeme|example|placeholder|test|dummy|mock)[A-Za-z0-9_\-]{20,}["\']'
        ),
        "Suspected hardcoded API key / token / password",
    ),
    (
        re.compile(r"(?i)authorization[\"']?\s*[:=]\s*[\"']?bearer\s+(?!<|\$\{)[A-Za-z0-9_\-.=]{24,}"),
        "Hardcoded Bearer token",
    ),
    (
        re.compile(r"\bsk-[A-Za-z0-9]{24,}\b"),
        "OpenAI / DeepSeek style secret key",
    ),
    (
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
        "GitHub personal/app token",
    ),
    (
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
        "Private key block",
    ),
    (
        re.compile(r"(?i)192\.168\.\d{1,3}\.\d{1,3}.*(password|passwd|token|secret)\s*[:=]\s*\S{8,}"),
        "LAN IP paired with credential",
    ),
]

TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".ets", ".dart", ".rs",
    ".json", ".json5", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".sh", ".ps1", ".cmd", ".md", ".txt", ".css", ".html", ".sql",
}

ALLOW_FILES = {
    "tools/check_secrets.py",
}


def git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout


def scan_text(rel_path: str, text: str) -> list[tuple[str, str, str]]:
    if rel_path.replace("\\", "/") in ALLOW_FILES:
        return []
    hits: list[tuple[str, str, str]] = []
    for regex, reason in BANNED_CONTENT:
        m = regex.search(text)
        if m:
            sample = m.group(0)[:16] + "..."
            hits.append((rel_path, reason, sample))
    return hits


def check_path(rel_path: str) -> str | None:
    norm = rel_path.replace("\\", "/")
    for pat in BANNED_PATHS:
        if re.search(pat, norm, re.I):
            return pat
    return None


def scan_all_tracked() -> int:
    root = Path(git("rev-parse", "--show-toplevel").strip() or ".")
    tracked = [line.strip() for line in git("ls-files").splitlines() if line.strip()]
    bad_paths: list[tuple[str, str]] = []
    bad_contents: list[tuple[str, str, str]] = []

    for rel in tracked:
        pat = check_path(rel)
        if pat:
            bad_paths.append((rel, pat))
            continue
        p = root / rel
        if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if p.stat().st_size > 2 * 1024 * 1024:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        bad_contents.extend(scan_text(rel, text))

    return report(bad_paths, bad_contents)


def changed_files(rev_range: str) -> list[str]:
    if ".." in rev_range:
        out = git("diff", "--name-only", "--diff-filter=AM", rev_range)
    else:
        out = git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", rev_range)
    return [line.strip() for line in out.splitlines() if line.strip()]


def added_lines(rev_range: str, rel_path: str) -> str:
    if ".." in rev_range:
        out = git("diff", "--unified=0", rev_range, "--", rel_path)
    else:
        out = git("diff-tree", "--no-commit-id", "-p", "--unified=0", "--root", rev_range, "--", rel_path)
    return "\n".join(line[1:] for line in out.splitlines() if line.startswith("+") and not line.startswith("+++"))


def scan_pre_push() -> int:
    stdin_lines = sys.stdin.read().strip().splitlines()
    bad_paths: list[tuple[str, str]] = []
    bad_contents: list[tuple[str, str, str]] = []

    for line in stdin_lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = parts[:4]
        if set(local_sha) == {"0"}:
            continue
        rev_range = f"{remote_sha}..{local_sha}" if set(remote_sha) != {"0"} else local_sha
        for rel in changed_files(rev_range):
            pat = check_path(rel)
            if pat:
                bad_paths.append((rel, pat))
                continue
            if Path(rel).suffix.lower() in TEXT_SUFFIXES:
                lines = added_lines(rev_range, rel)
                if lines:
                    bad_contents.extend(scan_text(rel, lines))

    return report(bad_paths, bad_contents)


def report(bad_paths: list[tuple[str, str]], bad_contents: list[tuple[str, str, str]]) -> int:
    if not bad_paths and not bad_contents:
        return 0
    print("\n[AVera Secret Gate] Blocked: potential secrets or banned files detected:\n", file=sys.stderr)
    for rel, pat in bad_paths:
        print(f"  PATH     {rel}  (matched {pat})", file=sys.stderr)
    for rel, why, sample in bad_contents:
        print(f"  CONTENT  {rel}  ({why}: {sample})", file=sys.stderr)
    print("\nRemove secrets / private files and use placeholders (<REDACTED> / env vars).", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="AVera secret and purity gate")
    parser.add_argument("--all", action="store_true", help="Scan all git-tracked files")
    args = parser.parse_args()
    if args.all:
        return scan_all_tracked()
    return scan_pre_push()


if __name__ == "__main__":
    raise SystemExit(main())
