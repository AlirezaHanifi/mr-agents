# Changelog

Entries describe the platform as it was on the date given.
Older entries are not rewritten when something changes later.

## 2.14.0 - 2026-11-03

- Released payments-api 2.14.0 with clearer error messages.
- Upgraded Redis to 7.2.5.

## 2.13.2 - 2026-09-21

- Upgraded cert-manager to 1.15.3.
- Added `IDEMPOTENCY_TTL_HOURS`, default 24.

## 2.13.0 - 2026-07-08

- Upgraded Longhorn from 1.5.5 to 1.6.2.
- Added `LEDGER_URL` so that the ledger address is no longer hard-coded.
- Set the database pool size default to 10.

## 2.12.0 - 2026-05-18

- Added a request timeout of 30 seconds and a rate limit of 600 per minute.
- Application logs are now deleted after 14 days.
- Raised the pod memory limit to 512Mi.

## 2.11.0 - 2026-02-10

- Moved PostgreSQL and Redis to Longhorn volumes.
