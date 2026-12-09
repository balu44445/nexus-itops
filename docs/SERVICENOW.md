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

The token must already have permission to create and update sandbox incident records. Token
acquisition and refresh are outside this increment. An HTTPS `*.service-now.com` origin with no
credentials, path, query, or fragment is required. The sandbox acknowledgement is operator-supplied;
the program cannot independently identify production versus development from an instance hostname.

The adapter uses:

- `POST /api/now/table/incident`: short description, diagnosis, local evidence in work notes, and a
  NEXUS incident UUID in `correlation_id`.
- `PATCH /api/now/table/incident/{sys_id}`: verified recovery in work notes. It does not set ServiceNow
  resolution state, which may need instance-specific closure fields and policy.

`ticket_error` and `ticket_sync_failed` expose integration failures without leaking tokens or response
bodies. No network retries run automatically. A timed-out POST may have created the external record;
manually inspect the sandbox using the correlation ID before attempting any reconciliation. Durable
outbox delivery and exactly-once ticket synchronization are future work.

The automated `scripts/demo.py` intentionally refuses REST mode. For a sandbox adapter exercise,
use the API explorer with local credentials to inject, scan, approve, and remediate. That opt-in sends
only local synthetic evidence to your sandbox. Keep the ordinary demo in mock mode.

The tests validate POST/PATCH requests through `httpx.MockTransport`, without network access.
Live ServiceNow authentication, ACL behavior, mandatory fields, business rules, and record creation
remain untested. No live ServiceNow result is claimed.

Official reference: [ServiceNow Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).
