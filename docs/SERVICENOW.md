# Optional ServiceNow Table API adapter

The complete MVP works with `SERVICENOW_MODE=mock`. It needs no ServiceNow instance or subscription.
Mock ticket references and corresponding events persist with the incident in SQLite.

## Sandbox-only opt-in

Only if you already have a development instance you control, configure these values in the ignored
`.env` file, then start the Python launcher. Compose intentionally stays mock-only.

```dotenv
SERVICENOW_MODE=rest
SERVICENOW_URL=https://your-dev-instance.service-now.com
SERVICENOW_TOKEN=<sandbox OAuth bearer token>
SERVICENOW_SANDBOX_ACK=sandbox-only
```

The token must already have permission to read, create, and update sandbox incident records. Token
acquisition and refresh are outside this increment. An HTTPS `*.service-now.com` origin with no
credentials, path, query, or fragment is required. The sandbox acknowledgement is operator-supplied;
the program cannot independently identify production versus development from an instance hostname.

The adapter uses:

- `POST /api/now/table/incident`: short description, diagnosis, local evidence in work notes, and a
  NEXUS incident UUID in `correlation_id`.
- `PATCH /api/now/table/incident/{sys_id}`: verified recovery in work notes. It does not set ServiceNow
  resolution state, which may need instance-specific closure fields and policy.
- `GET /api/now/table/incident`: bounded correlation lookup with only `sys_id`, `number`, and
  `correlation_id`. Lookup never follows a returned next-page link or creates a record.

`ticket_error` and `ticket_sync_failed` expose integration failures without leaking tokens or response
bodies. Delivery intents are durable SQLite jobs. Never-started pending work can be dispatched after
restart, but an attempted request is not automatically replayed. A timed-out POST may have created
the external record; inspect the sandbox using the correlation ID before authorizing a retry.
See [delivery states](TICKET_DELIVERY.md) and [operator-confirmed reconciliation](RECONCILIATION.md).
Exactly-once delivery and automatic external reconciliation are not claimed.

The automated `scripts/demo.py` intentionally refuses REST mode. For a sandbox adapter exercise,
use the API explorer with local credentials to inject, scan, approve, and remediate. That opt-in sends
only local synthetic evidence to your sandbox. Keep the ordinary demo in mock mode.

The tests validate POST/PATCH requests through `httpx.MockTransport`, without network access.
Live ServiceNow authentication, ACL behavior, mandatory fields, business rules, and record creation
remain untested. No live ServiceNow result is claimed.

For the free, reproducible resilience demo, use `python scripts/smoke.py --ticket-failure`. It starts
an isolated mock-only lab, deliberately fails one mock create, verifies local recovery while the
ticket is blocked, and completes a reviewed retry. `SERVICENOW_MOCK_CREATE_FAILURES` accepts 0-5
mock create failures (default 0); the normal smoke harness explicitly sets it to 0. The failure demo
sets it to 1. This simulates a delivery outage without contacting an external ServiceNow instance.

`python scripts/smoke.py --ticket-reconciliation` instead saves a mock record and loses its
acknowledgement. The mock ledger is separate from delivery intent storage and can persist across
controller restarts; the isolated harness puts both databases in its temporary directory. The demo
attaches the existing record after preview and fresh-ID confirmation, with one original create
attempt. `SERVICENOW_MOCK_LOST_CREATE_ACKS` controls 0-5 such injected acknowledgement losses.

Official reference: [ServiceNow Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).
