# Perfeng-pinned provider source qualification

## TL;DR

- Keep the Perfeng kind entry point at `scripts/local_kind.py` with its
  literal source declarations and isolated module command.
- Qualify future changes with the actual Perfeng lock reader and archive
  launcher before proposing a new provider pin.
- Preview comparison in synthetic state establishes compatibility for the
  inspected provider revisions.

## Selected source

The Perfeng reader and launcher at
[consumer revision 27a53f7](https://github.com/stanimirivanov/perfeng-environment/tree/27a53f79051bc158e0800b49c93200420571c474)
selected [provider revision 59b1754](https://github.com/stanimirivanov/k8s-infrastructure/commit/59b175492aad9d4b0900d03fe04dd0b2ff60c8eb).
Replay also checked [provider revision 8550d35](https://github.com/stanimirivanov/k8s-infrastructure/commit/8550d35685a1afe1cc50d732e5a8e6f0cedf7672)
with the same consumer compatibility fields. The selected lock was
read from its original location. Candidate validation used a revision
substitution in memory.

## Local kind source and command

The consumer's
[lock validator](https://github.com/stanimirivanov/perfeng-environment/blob/27a53f79051bc158e0800b49c93200420571c474/scripts/infrastructure_lock.py)
checks the provider origin and profile paths through Git object reads.
It checks the cluster name, loopback API binding, node image, and all
three node roles and labels from
[the cluster configuration](../../clusters/local-kind/perfeng-local/cluster-config.yaml).

The reader parses [the kind entry point](../../scripts/local_kind.py) as
Python source. Preserve each of these as an ordinary top-level literal
assignment to one name.

| Declaration | Value |
|:--|:--|
| `NAME` | `"perfeng-local"` |
| `NODE_IMAGE` | The exact digest-pinned image from the selected lock and profile |
| `ACTIONS` | `("up", "ensure", "health", "down")` |
| `COMMAND_TIMEOUT` | `600` |

An import or a computed value cannot satisfy the reader. The entry
point also needs to stay free of a literal `DORMANT_MESSAGE`. Keep
the `scripts.local_kind` module executable using `runpy` and preserve
the selected profile's paths. The archive launcher and Argo CD rely
on its `--state-root` and dedicated `kind-perfeng-local` context and
kubeconfig semantics.

## Offline replay evidence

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

```sh
python -m scripts.infrastructure_release validate --infrastructure-root "$provider_repo"
python -m scripts.infrastructure_runtime cluster health --infrastructure-root "$provider_repo"
```

A later extraction can move internal behavior behind the existing
source entry point after demonstrating static-reader and archive-command
parity. Keep the reviewed profile and executable boundary available for
the original pin.
