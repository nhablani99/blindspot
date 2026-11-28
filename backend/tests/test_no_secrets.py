import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SECRET_KEY_PATTERN = r"sk_(test|live)_[A-Za-z0-9]{20,}"
ALLOWED_ENV_FILES = {".env.example", ".env.local.example"}


# Run git in the repo root and return stdout.
def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout


# 10a. No .env file (other than the documented examples) is tracked.
def test_no_env_files_tracked():
    tracked = _git("ls-files").splitlines()
    env_files = [p for p in tracked if re.search(r"(^|/)\.env", p) and Path(p).name not in ALLOWED_ENV_FILES]
    assert env_files == []


# 10b. No .env file was ever added in any commit on any branch.
def test_no_env_files_in_history():
    added = _git("log", "--all", "--diff-filter=A", "--name-only", "--format=").splitlines()
    env_files = sorted({p for p in added if re.search(r"(^|/)\.env", p) and Path(p).name not in ALLOWED_ENV_FILES})
    assert env_files == []


# 10c. No Clerk secret key appears in tracked files or anywhere in history.
def test_no_clerk_secret_keys_committed():
    assert not _grep_has_match(), "a Clerk secret key is in a tracked file"
    history = _git("log", "--all", "-p", "-G", SECRET_KEY_PATTERN, "--format=%H")
    assert re.search(SECRET_KEY_PATTERN, history) is None

    # The real key, if present locally, must never appear in history.
    real_key = os.environ.get("CLERK_SECRET_KEY")
    if real_key:
        assert _git("log", "--all", "-S", real_key, "--format=%H").strip() == ""


# git grep exits 1 when nothing matches; treat that as "no match".
def _grep_has_match() -> bool:
    result = subprocess.run(
        ["git", "-C", str(REPO), "grep", "-E", "-I", "-q", SECRET_KEY_PATTERN],
        capture_output=True,
    )
    return result.returncode == 0
