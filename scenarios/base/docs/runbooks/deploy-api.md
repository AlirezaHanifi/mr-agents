# Deploying the API

Deployments go through a merge request that changes `deploy/api/values.yaml`.
Do not edit the running deployment by hand unless you are handling an incident.

## Build and push

```bash
docker build -f deploy/api/Dockerfile -t registry.example.internal/copperfinch/payments-api:2.14.0 .
docker push registry.example.internal/copperfinch/payments-api:2.14.0
```

## Roll out

```bash
helm upgrade --install payments-api charts/api -f deploy/api/values.yaml
kubectl -n payments rollout status deploy/payments-api
```

A rollout can look slow while old pods finish their work. The API gives up on a
request after 30 seconds, so no old request lives longer than that.

## Roll back

```bash
kubectl -n payments rollout undo deploy/payments-api
```

## During an incident

If the ledger service moves, you can point the API at it without a release:

```bash
kubectl -n payments set env deploy/payments-api LEDGER_URL=http://ledger.example.internal
```

Open a merge request afterwards so that the repository matches the cluster.

If customers report duplicate charges after retries, check that Redis is up and
consider raising `IDEMPOTENCY_TTL_HOURS`.

## Things that surprise people

- Clients that send more than 600 requests per minute get HTTP 429.
- Application logs are kept for 14 days and then deleted. Export what you need
  for a postmortem early.
