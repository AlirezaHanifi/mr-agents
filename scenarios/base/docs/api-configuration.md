# API configuration

The API reads two kinds of settings: Helm values that shape the deployment, and
environment variables that the process reads at start.

## Helm values

These live in `deploy/api/values.yaml`.

| Value | Default | Meaning |
| --- | --- | --- |
| `replicaCount` | `2` | Number of API pods. |
| `timeouts.requestSeconds` | `30` | A request is cancelled after this time. |
| `rateLimit.perMinute` | `600` | Requests allowed per client each minute. |
| `logging.level` | `info` | One of `debug`, `info`, `warning`. |
| `logging.retentionDays` | `14` | Days that application logs are kept. |

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | none | PostgreSQL connection string. Required. |
| `REDIS_URL` | `redis://localhost:6379/0` | Where idempotency keys are stored. |
| `LEDGER_URL` | `http://ledger.example.internal` | Base address of the ledger service. |
| `DB_POOL_SIZE` | `10` | Connections each pod may open. |
| `IDEMPOTENCY_TTL_HOURS` | `24` | How long a repeated request is recognised. |

## Changing a setting

Change the value in a merge request and roll out as described in the
[deployment runbook](runbooks/deploy-api.md). A running pod does not notice a
new environment variable until it is restarted.
