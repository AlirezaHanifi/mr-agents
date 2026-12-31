# Upgrading storage

Longhorn holds the volumes of PostgreSQL and Redis. Treat an upgrade like a
database change: take a backup first and do it when someone else is around.

## Current state

The cluster runs Longhorn 1.6.2.
Longhorn 1.6.2 is the newest release that supports k3s v1.30.

## Before you start

1. Check that every volume is healthy in the Longhorn UI.
2. Take a database backup and confirm that it restores.
3. Read the upgrade notes of the target release on `docs.example.internal`.

## Upgrade

Change `longhorn_version` in `inventory/hosts.yml` in a merge request. After it
is merged, run the chart upgrade from the server node.

To reinstall the release we have now, for example after a failed node, run:

```bash
helm upgrade --install longhorn longhorn/longhorn \
  --namespace longhorn-system --version 1.6.2
```

## After the upgrade

Watch the manager pods until all of them are ready:

```bash
kubectl -n longhorn-system get pods -w
```

Volumes rebuild one replica at a time. Wait for them to finish before you touch
another node.

## If it goes wrong

Do not downgrade the chart. Longhorn does not support it. Restore the volumes
from backup instead, and write down what happened.
