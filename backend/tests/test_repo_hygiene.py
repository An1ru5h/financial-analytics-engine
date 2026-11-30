"""Secrets never enter the repository or a container image.

Runs with the rest of the suite, so a commit that adds a key file or pastes
a live key into code fails CI before it reaches the remote. Rotating a key
that has already leaked is a separate step, done in the provider's console.
"""
import os
import re
import subprocess

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(BACKEND)

# Files that hold secrets or customer data and must never be tracked.
FORBIDDEN_FILES = re.compile(
    r"(^|/)(\.env(\.[^/]*)?|render\.env|[^/]*\.env)$|firebase-service-account[^/]*\.json$|"
    r"serviceAccountKey[^/]*\.json$|-firebase-adminsdk-[^/]*\.json$|\.(pem|key|p12|pfx)$|"
    # A copy of a database is still a database. A bare \.(db|sqlite3?)$ missed
    # sidwell.db.bak-20261130-153654, sidwell.db-wal and dump.db.gz -- all of
    # which hold users, email addresses, OTP hashes and encrypted credentials.
    r"\.(db|sqlite3?)([.\-][^/]*)?$|"
    r"(^|/)secrets/"
)
ALLOWED_FILES = {".env.example", "sidwell.env.example"}

# Live credentials by their well-known shapes.
KEY_PATTERNS = {
    "OpenRouter key": re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}"),
    "Anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "OpenAI key": re.compile(r"sk-(proj-)?[A-Za-z0-9]{32,}"),
    "AWS access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "private key": re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "Resend key": re.compile(r"\bre_[A-Za-z0-9]{20,}"),
    "Sidwell API key": re.compile(r"sid_live_[A-Za-z0-9_\-]{40,}"),
    "Slack webhook": re.compile(r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{20,}"),
}


def _tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git isn't available here")
    return [f for f in out.stdout.splitlines() if f]


def test_no_secret_or_data_files_are_tracked():
    bad = [f for f in _tracked_files()
           if FORBIDDEN_FILES.search(f) and os.path.basename(f) not in ALLOWED_FILES]
    assert bad == [], f"These files must not be committed (add them to .gitignore): {bad}"


def test_no_live_keys_in_tracked_files():
    hits = []
    for f in _tracked_files():
        path = os.path.join(REPO, f)
        if (f.endswith((".lock", ".png", ".jpg", ".ico", ".woff2", ".pdf", ".xlsx")) or "node_modules" in f
                or not os.path.isfile(path) or os.path.getsize(path) > 2_000_000):
            continue
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        for name, pattern in KEY_PATTERNS.items():
            if pattern.search(text):
                hits.append(f"{f}: {name}")
    assert hits == [], f"Live credentials found in tracked files (remove and rotate them): {hits}"


def test_the_image_build_excludes_secrets_and_data():
    ignored = open(os.path.join(BACKEND, ".dockerignore"), encoding="utf-8").read().splitlines()
    for entry in (".env", "render.env", "firebase-service-account*.json", "*.db", "*.pem", "*.key"):
        assert entry in ignored, f".dockerignore must exclude {entry}"
