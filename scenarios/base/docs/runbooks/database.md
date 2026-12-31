# Database

PostgreSQL runs in the `payments` namespace with one primary and no standby.
This is a demo cluster, so a restart is an acceptable fix.

## Connecting

Put the password in `~/.pgpass` and protect the file, or `psql` will ignore it:

```bash
chmod 600 ~/.pgpass
psql -h localhost -U payments payments
```

Forward the port first:

```bash
kubectl -n payments port-forward svc/postgres 5432:5432
```

## Connection pool

Each API pod opens at most 10 database connections.
Raise `DB_POOL_SIZE` only after checking `max_connections` on the server.

## Backups

A dump is taken every night. Database backups are kept for 30 days.

To restore into an empty database:

```bash
pg_restore -h localhost -U payments -d payments_restore latest.dump
```

## Slow queries

Check for long-running statements before you restart anything:

```sql
select pid, now() - query_start as runtime, query
from pg_stat_activity
where state = 'active'
order by runtime desc;
```

If one statement has been running for more than 10 minutes, find out who
started it before you cancel it.
