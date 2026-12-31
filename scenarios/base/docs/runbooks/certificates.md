# Certificates

cert-manager issues the certificate for `payments.example.internal` from the
internal certificate authority. Most of the time nobody has to do anything.

## Renewal

cert-manager renews a certificate 14 days before it expires. You can see the
next renewal time with:

```bash
kubectl -n payments describe certificate payments-tls
```

## Reinstalling cert-manager

The nodes cannot reach the internet, so apply the manifest from the mirror:

```bash
kubectl apply -f https://mirror.example.internal/cert-manager/v1.15.3/cert-manager.yaml
```

The matching upstream notes are at
<https://docs.example.internal/cert-manager/v1.15.3/releases/>.

## A certificate is stuck

1. Look at the certificate request and its events.
2. Check that the issuer is ready.
3. Delete the failed request. cert-manager creates a new one.

```bash
kubectl -n payments get certificaterequest
kubectl get clusterissuer internal-ca -o wide
```

## Replacing the authority

Rotating the internal authority is a planned change. Announce it first, since
every client has to trust the new root before the old one is removed.
