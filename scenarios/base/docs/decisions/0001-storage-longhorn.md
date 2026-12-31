# 0001: Use Longhorn for persistent volumes

- Date: 2026-02-10
- Status: accepted

## Context

In February 2026 the database and the cache kept their data on the local disk of
whichever node they landed on. Losing that node meant losing the data. We wanted
replicated volumes without running a separate storage system.

## Options

1. Local volumes plus frequent backups.
2. Longhorn.
3. An external storage appliance, which this demo cluster does not have.

## Decision

We chose Longhorn and installed version 1.6.2, the current chart on that day,
with two replicas per volume.

## Consequences

- A node can be drained without losing data.
- Each volume takes twice the disk space.
- Upgrades need the care described in the storage runbook.
- We accepted that downgrading the chart is not possible.

This record describes the decision as it was taken. Later changes get their own
record rather than an edit here.
