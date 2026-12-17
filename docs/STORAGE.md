# Database upgrades and restart safety

Version 0.6 enforces one controller for each canonical local database path. The controller acquires
ownership before opening SQLite, upgrading its schema, or recovering interrupted work. Linux and
macOS local filesystems are supported. This preserves the single-worker design; it does not add
distributed failover or an exactly-once execution guarantee.

## Upgrade an existing local lab

1. Stop the Python launcher or Compose stack. Keep the runtime data and your private `.env`.
2. Back up the controller database and mock ledger before starting newer source. Use SQLite's backup
   API or a SQLite-aware tool. Do not copy only a live `.db` file while its WAL may contain records.
3. Start the new release normally. It upgrades recognized schemas in one transaction. A failed
   migration rolls back its DDL and version updates; incompatible or future layouts stop startup.
4. Check `/health`: v0.9 reports `database_schema: 3` and `controller_guard: exclusive-local`.
   Confirm your history, evidence, and delivery jobs remain visible after reconnecting to the console.

For the default Python paths, this optional backup example uses only the standard library. Run it
after stopping the lab. It refuses to overwrite an existing backup directory. Adapt paths if you
configured another controller database or mock ledger.

```sh
python - <<'PY'
import sqlite3
from contextlib import closing
from pathlib import Path

backup = Path("data/backup-before-v09")
backup.mkdir(mode=0o700)
for original in [Path("data/nexus.db"), Path("data/mock-servicenow.db")]:
    if not original.is_file():
        continue
    target = backup / original.name
    with target.open("xb"):
        pass
    target.chmod(0o600)
    with closing(sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
    print("Backed up", original)
PY
```

Backups contain incident history and ticket references; keep them private. The controller database
and mock ledger are separate files, so stop both writers to capture a mutually consistent pair.
Do not run older source against an upgraded database; restore a matching backup into a separate,
stopped lab if you need to return to an earlier release. There are no automatic downgrade steps.

## Schema contract

| Schema version | Meaning |
| --- | --- |
| 0 | Unversioned legacy database, or an empty file |
| 1 | Incidents, audit, and durable delivery jobs adopted as the versioned baseline |
| 2 | Per-incident audit index on `(incident_id, seq)` |
| 3 | Durable execution-control contract; older binaries refuse the database |

Known early history with incidents/audit but no job table gains an **empty** queue. Historical
ticket writes are not reconstructed or replayed. Existing job payloads, statuses, attempts, audit
sequence IDs, and incident documents remain unchanged during migration. Engine interruption handling
runs afterward and can deliberately mark unfinished work failed or in review.

Schema 3 adds no tables; execution-control state lives in global audit events. Advancing the schema
contract prevents older controllers from opening the file and silently ignoring a recorded pause.
Read [staging controls](PRODUCTION_READINESS.md) before enabling new execution.

SQLite `user_version` is the schema marker. Do not manually lower it or delete tables to bypass an
upgrade failure. Names, declared column types, primary-key markers, required non-null fields, and
known table layouts are checked before adoption. These checks are not a repair tool or a complete
integrity/provenance proof. The original database should remain available for investigation.

## Controller ownership

The guard is a nonblocking kernel file lock on `<canonical database path>.controller.lock`.
Starting another controller using that database fails with **Another NEXUS controller owns this
database** before it can modify records. Stop the original launcher and use one controller worker.
Canonical directory/symlink aliases use the same guard. Independent `:memory:` databases are isolated.

The guard file normally remains after shutdown. Its existence does not mean a controller is active.
The kernel releases ownership when its process exits or crashes; a new controller can then start.
**Do not delete or replace a live guard file**, which could create a second inode and bypass ownership.
If startup still reports another owner, find and stop that lab process instead of removing files.

This is advisory coordination among NEXUS application processes. Other SQLite tools can bypass it.
Network filesystems, hard-linked database aliases, multiple hosts, and distributed workers are outside
the supported design. Direct `Store` use is an internal/testing interface and does not acquire an
application guard. In-process async locks still serialize recovery and delivery.

## Reproduce a crash during verification

```sh
python scripts/restart_smoke.py
```

The runner owns temporary credentials, databases, loopback ports, and service processes. It:

1. Starts inventory, orders, and a mock-only controller and detects a memory-pressure incident.
2. Approves its plan, then proves a competing controller fails without altering the live incident.
3. Executes the recovery with a longer verification interval in this fixture only. Once the local
   action has restored orders, it forcibly exits only the runner's controller process.
4. Restarts on the same database with automatic sampling disabled for inspection. The execution is
   failed/interrupted, its approval remains consumed, and explicit replay is blocked.
5. Performs three fresh read observations. Stable health resolves as `external_recovery`, without
   claiming that the interrupted execution had completed its required verification.
6. Checks one service restore, one execution-start event, one interruption event, and one delivered
   create/note attempt each. It checks workflow consistency and saves the raw evidence in
   `reports/restart-<run-id>/restart.json`, then stops all owned processes.

Ticket writes interrupted in flight remain in review; they are not silently repeated. This runner's
crash occurs after successful ticket creation and during service verification. Other ticket failure
cases remain covered by the dedicated delivery tests and demos. See [validation](VALIDATION.md).
