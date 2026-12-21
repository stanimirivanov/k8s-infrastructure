# Perfeng archive observations

## TL;DR

- Local kind results were recorded on 2026-11-30 in `7348bc0` and Argo CD results in `7535b43` on the same day.
- The examples below belong to that consumer checkout. They do not authorize a new pin or live execution.
- Use the [automated offline gate](../development/provider-consumer-pin-qualification.md#automated-offline-gate) for current changes.

## Selected source

The Perfeng reader and launcher at
[consumer revision 27a53f7](https://github.com/stanimirivanov/perfeng-environment/tree/27a53f79051bc158e0800b49c93200420571c474)
selected [provider revision 59b1754](https://github.com/stanimirivanov/k8s-infrastructure/commit/59b175492aad9d4b0900d03fe04dd0b2ff60c8eb).
Replay also checked [provider revision 8550d35](https://github.com/stanimirivanov/k8s-infrastructure/commit/8550d35685a1afe1cc50d732e5a8e6f0cedf7672)
with the same consumer compatibility fields. The selected lock was
read from its original location. Candidate validation used a revision
substitution in memory.

## Offline replay evidence

These observations describe the historical revisions listed above.
Use the [automated gate](../development/provider-consumer-pin-qualification.md#automated-offline-gate) for the current candidate.

1. Ran the real consumer `infrastructure_release.validate` against its
   selected pin. Used its `revision_reader` and `validate_source` with
   the same contract fields for the candidate.
2. Replaced each required assignment individually with a valid Python
   import in the reader fixture. All four were refused, as were a literal
   `DORMANT_MESSAGE` and a changed `clusterLifecycle` path.
3. Used the actual consumer
   [archive launcher](https://github.com/stanimirivanov/perfeng-environment/blob/27a53f79051bc158e0800b49c93200420571c474/scripts/infrastructure_runtime.py)
   to extract each Git archive and build the isolated Python command.
   Replayed all four actions with `--execute` unset from within each
   archive and from a separate directory.
4. Compared stdout, stderr, and exit status after substituting only
   the archive root placeholder. All four previews matched and exited
   zero. The synthetic state directory stayed empty, and none of the
   tool traps for Docker, kind, kubectl, Helm, or OpenTofu ran.

For a quick replay of the currently selected pin, run these existing
commands from a Perfeng checkout with its locked Python environment.
Supply an ordinary local `k8s-infrastructure` Git clone that contains
the selected commit.

```sh archived
python -m scripts.infrastructure_release validate --infrastructure-root "$provider_repo"
python -m scripts.infrastructure_runtime cluster health --infrastructure-root "$provider_repo"
```

A later extraction can move internal behavior behind the existing
source entry point after demonstrating static-reader and archive-command
parity. Keep the reviewed profile and executable boundary available for
the original pin.

## Argo CD offline evidence

- The actual Perfeng lock reader accepted the original pin and
  [provider revision 7348bc0](https://github.com/stanimirivanov/k8s-infrastructure/commit/7348bc063a7e0d399feabbd2e0806158141f7c23)
  after checking the local-kind contract. It rejected each imported
  substitute for the three literals, a dormant marker, and a changed
  `argoCDLifecycle` path.
- The actual isolated archive command matched `validate`, `bootstrap`
  and `health` previews from both working directories. Stdout, stderr,
  and return codes matched with only the archive root normalized.
  The empty scratch state and native tool traps were untouched.
- The archive runner resolved both `local_kind` and `argocd_status`
  from its selected extracted provider. Existing Argo CD operation
  and status fixtures passed on both revisions (25 on the pin and 27
  on the candidate).

Replay the selected pin's configuration validation from an ordinary
Perfeng checkout and its locked Python environment.

```sh archived
python -m scripts.infrastructure_runtime argocd validate --infrastructure-root "$provider_repo"
```
