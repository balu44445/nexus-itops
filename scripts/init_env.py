import os
import secrets

from common import ROOT

path = ROOT / ".env"
content = (
    "# Local demo only. Generated secrets; never commit this file.\n"
    f"NEXUS_OPERATOR_TOKEN={secrets.token_urlsafe(32)}\n"
    f"NEXUS_APPROVER_TOKEN={secrets.token_urlsafe(32)}\n"
    f"DEMO_ADMIN_TOKEN={secrets.token_urlsafe(32)}\n"
    "DEMO_URL=http://127.0.0.1:8001\n"
    "INVENTORY_URL=http://127.0.0.1:8002\n"
    "NEXUS_DB_PATH=data/nexus.db\n"
    "NEXUS_POLL_SECONDS=2\n"
    "NEXUS_MONITOR_ENABLED=true\n"
    "SERVICENOW_MODE=mock\n"
)
try:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    print(".env already exists; left unchanged.")
else:
    with os.fdopen(descriptor, "w") as file:
        file.write(content)
    print("Created .env with three separate local credentials (not displayed).")
