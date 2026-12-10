import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Permit source-tree tooling to import nexus when invoked as `python scripts/name.py`.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def local_ports(env: dict[str, str]) -> dict[str, int]:
    ports = {
        name: int(env.get(f"{name.upper()}_PORT", str(default)))
        for name, default in [("nexus", 8000), ("demo", 8001), ("inventory", 8002)]
    }
    if len(set(ports.values())) != 3 or any(not 1024 <= p <= 65535 for p in ports.values()):
        raise ValueError("Three distinct local ports between 1024 and 65535 are required")
    return ports


def environment() -> dict[str, str]:
    """Read our generated KEY=value file; existing environment values take precedence."""
    values = {}
    path = ROOT / ".env"
    if os.environ.get("NEXUS_SKIP_ENV_FILE") != "true" and path.exists():
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value
    return {**values, **os.environ}
