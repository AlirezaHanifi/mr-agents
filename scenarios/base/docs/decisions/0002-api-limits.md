# 0002: Limits for the payments demo API

- Date: 2026-05-18
- Status: accepted

## Context

A load test in May 2026 showed that one badly written client could tie up every
worker. Requests had no upper time limit at that point, and logs grew until the
node's disk was full.

## Decision

On that day we set the following:

- a request timeout of 30 seconds,
- a rate limit of 600 requests per minute for each client,
- log retention of 14 days,
- a memory limit of 512Mi for each pod.

## Why these numbers

The slowest honest request in the load test took 11 seconds. The rate limit was
about five times the busiest client we had seen. Two weeks of logs covered every
incident review we had held so far, and pods stayed well under 512Mi.

## Consequences

Clients must handle HTTP 429 and retry with the same idempotency key. The values
live in `deploy/api/values.yaml`; this record is not updated when they change.
