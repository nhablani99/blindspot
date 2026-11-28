import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


# Load backend/.env into os.environ without overriding real env vars.
def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(BACKEND_DIR / ".env")
