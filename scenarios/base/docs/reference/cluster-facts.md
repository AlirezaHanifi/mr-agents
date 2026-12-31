# Cluster facts

One page to check before you type a command. If a value here disagrees with the
file in the "Set in" column, the file is right and this page needs a fix.

## Versions

| Component | Version | Set in |
| --- | --- | --- |
| k3s | v1.30.4+k3s1 | `inventory/hosts.yml` |
| Longhorn chart | 1.6.2 | `inventory/hosts.yml` |
| cert-manager | 1.15.3 | `inventory/hosts.yml` |
| PostgreSQL | 16.4 | `inventory/hosts.yml` |
| Redis | 7.2.5 | `inventory/hosts.yml` |
| payments-api image | 2.14.0 | `deploy/api/values.yaml` |

## Nodes

| Node | Role | Address |
| --- | --- | --- |
| cf-server-1 | server | 192.0.2.10 |
| cf-agent-1 | agent | 192.0.2.21 |
| cf-agent-2 | agent | 192.0.2.22 |

## Names

The API is reachable inside the network as `payments.example.internal`.
Images come from `registry.example.internal`.
Documentation of third-party components is mirrored on `docs.example.internal`,
because the nodes have no route to the internet.

## Who to ask

The platform rota owns the nodes and everything in `inventory/`.
The API team owns `deploy/api/` and `app/`.
