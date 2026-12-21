# Perfeng-pinned provider source qualification

## TL;DR

- Keep the Perfeng kind entry point at `scripts/local_kind.py` with its
  literal source declarations and isolated module command.
- Qualify future changes with the actual Perfeng lock reader and archive
  launcher before proposing a new provider pin.
- Preserve the Argo CD literals, module actions, ownership and status
  dependencies for the reviewed pins.
- Preview comparison in synthetic state establishes compatibility for the
  inspected provider revisions.

## Automated offline gate

Run `uv run --locked --offline --no-sync python -m pytest -q --disable-socket harness/tests/test_perfeng_pin.py`
after bootstrap, or run `make verify`. Use a full clone with the reviewed
Infrastructure origin and [original commit](#selected-source). The validation
job stages history during checkout. Tests do not fetch. A missing commit or
reader is **incomplete** and blocks verification. Restore the exact fixture
from Git or stage the reviewed history before returning offline. A source
tarball alone cannot supply this history.

[Infrastructure's replay](../../harness/tests/test_perfeng_pin.py) validates
the original lock against Git. It snapshots tracked working files into a
temporary repository, including unstaged edits and staged additions. Stage
new files before running the gate. The original index and refs stay untouched.
Only the revision changes in the in-memory candidate lock. The same reader
checks the candidate commit. The consumer extracts both complete Git archives,
so an incompatible path anywhere in the tree can block launch.

The four cluster and three Argo CD actions run through the consumer's isolated
command from each archive and an unrelated directory. Native tool traps
must stay silent and the synthetic state root must stay empty, including
receipts. Exit status must be zero. Compare both streams byte for byte
with only the archive root replaced. One reviewed message differs for
`cluster ensure`. [#244](https://github.com/stanimirivanov/k8s-infrastructure/issues/244)
added the health check after fresh creation. The test requires the exact
old sentence on the pin and the exact updated sentence on the candidate.

This proves **source** acceptance and **preview** behavior for those actions.
[Installed package checks](harness.md#installed-package-checks) are separate.
Neither proves live health, ownership or consumer rollout. If comparison
fails, retain the existing selection, restore the compatible launcher or
portable archive path and repeat the gate. Perfeng Environment owns the
real lock, its [acceptance command](#offline-replay-evidence), any later
repin and rollback to the prior reviewed revision.

## Reader provenance

No consumer release fixture was available for this revision. The
[reviewable Git patch](../../harness/tests/fixtures/perfeng/27a53f7.patch)
contains the original `deployments/local-infrastructure.json` and four
unmodified modules under `scripts/` from the consumer revision below.
They are `infrastructure_lock.py`, `infrastructure_release.py`,
`infrastructure_runtime.py` and `workspace.py`. Apache-2.0 section 4
permits redistribution. The [consumer license](https://github.com/stanimirivanov/perfeng-environment/blob/27a53f79051bc158e0800b49c93200420571c474/LICENSE)
matches the included [LICENSE](../../LICENSE) byte for byte. The revision
contains no NOTICE file. The modules use Python 3.12 and PyYAML 6.0.3
from both locks. The replay verifies the patch SHA-256 before applying it
in scratch space, then checks the staged sources with Ruff and ty.

For a reviewed refresh, prefer a consumer-published verified fixture.
Otherwise review the dependency closure, notices and redistribution terms
again. In the consumer clone, compare the patch with the output of
`git diff --no-renames --no-ext-diff --full-index "$(git hash-object -t tree /dev/null)" 27a53f79051bc158e0800b49c93200420571c474 -- deployments/local-infrastructure.json scripts/infrastructure_lock.py scripts/infrastructure_release.py scripts/infrastructure_runtime.py scripts/workspace.py`.
Review the diff, updated [digest](../../harness/tests/fixtures/perfeng/replay.py)
and pin together. Never edit the validator to accept provider changes.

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

These observations describe the historical revisions listed above.
Use the [automated gate](#automated-offline-gate) for the current candidate.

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

## Argo CD source and command

The same consumer validates [`scripts/argocd.py`](../../scripts/argocd.py)
after validating the local-kind profile and source. It expects ordinary
top-level literal assignments for `NAMESPACE = "argocd"`,
`OWNER = "k8s-infrastructure"`, and
`ACTIONS = ("validate", "bootstrap", "health")`. It rejects a literal
`DORMANT_MESSAGE`. The pinned
[bootstrap directory](../../clusters/local-kind/perfeng-local/addons/argocd/kustomization.yaml)
must retain the selected release, namespace and owner labels. The reader
also validates the approved Redis image and pull-policy patch where present.

The runtime loads `scripts.argocd` from the extracted provider root and
passes the same dedicated `--state-root` as local kind. The Argo CD module
uses the kind module's kubeconfig helper, context, command execution and
failure type. Keep `scripts.argocd_status` available to the Argo CD module
and preserve bounded controller rollouts and diagnostic redaction. Both
entry points bind the archive's own `argo_cd.Bootstrap` and
`argo_cd.Controllers` from `src/k8s_infrastructure_provider/`. A newer
local installation must never supply missing code for the pin.

## Metrics preview

Perfeng's archive launcher calls `scripts.resource_metrics health` with the
consumer state root. Replay `provider_command(source, "metrics", "health", execute=False)`
from both the extracted archive and a separate directory. Compare exit status,
stdout and stderr for the selected pin, base and candidate. The preview must
not consult the cluster or issue keys. Live consumer health also checks the
owner and selected CA before delegation. That acceptance is separate.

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

```sh
python -m scripts.infrastructure_runtime argocd validate --infrastructure-root "$provider_repo"
```
