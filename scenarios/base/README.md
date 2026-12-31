# Copperfinch demo platform

A small k3s cluster that runs a payments-like demo API. Nothing here handles real
money: the API exists so that the platform has something realistic to run.

## What is in this repository

- `inventory/` lists the three nodes and the versions of the platform components.
- `deploy/api/` holds the Helm values and the Dockerfile of the API.
- `app/` is the API's settings module.
- `docs/` has the reference tables, runbooks and decision records.

## The stack

The cluster is one server node and two agent nodes.
Storage is provided by Longhorn 1.6.2, with certificates from cert-manager.
The API keeps its data in PostgreSQL and uses Redis 7.2.5 for idempotency keys.

## The API

We run two replicas behind Traefik. The demo currently runs payments-api 2.14.0.
A request that takes longer than half a minute is cancelled, and the client gets
an error it can safely retry.

## Running it on a laptop

Start a local PostgreSQL and Redis, then set the connection settings:

```bash
export DATABASE_URL=postgresql://payments@localhost:5432/payments
export LEDGER_URL=http://ledger.example.internal
python -m app.server
```

Every other setting has a default. They are all listed in
[the configuration reference](docs/api-configuration.md).

## Where to look next

- [Cluster facts](docs/reference/cluster-facts.md) for versions and addresses.
- [Deploying the API](docs/runbooks/deploy-api.md) before you roll anything out.
- [Changelog](CHANGELOG.md) for what changed and when.
