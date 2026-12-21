# Registered plan format evaluation

## TL;DR

- Recorded 2026-12-16 in `7f6a31f` for the private formats below.
- Native checks accepted modified inputs. Keep the independent checks in the [compatibility contract](../development/registered-kind-lifecycle.md#saved-plan-compatibility).
- These synthetic results grant no permission to apply or destroy a target.

The registered launcher checks OpenTofu 1.13.10 and the staged kind 0.0.4
selection with `version -json` before using private formats. Read-only
`init -lockfile=readonly` installs the provider from the reviewed mirror.
Neither operation compares bytes inside an approved plan.

| Evidence | What it establishes | What still needs a local check |
| --- | --- | --- |
| `show -json` format 1.2 | One shared filter checks binding, inputs, provider configuration, root resource, drift, action and topology. It selects the create after-image or delete before-image. | Appending a comment to either embedded file passed the same 1.13.10 show filter and failed the archive check. For create, keep the exact ZIP inventory, root manifest, reviewed source and serialized lock comparison including the generated header. |
| Native enforced plan encryption and `show` | OpenTofu decrypts with the target key and rejects plaintext. | In a disposable 1.13.10 fixture, adding an extra top-level field to valid ciphertext still passed `show`. Keep the strict v0 envelope and metadata checks. Never unpack destroy state. |
| `graph -plan` | A failed graph stops execution, including a stale plan. | Graph success alone does not identify the embedded backend. Reduce the private trace stream to local-type and exact default-workspace read, write and backup matches. Discard the stream. |
| Dedicated state and operation receipts | The approved digest, target lock, daemon, live UID and state checks remain independent of plan shape. | A confirmed apply resumes verification against its receipt. Replaying a pre-apply freshness check after a successful write would reject that recovery. |

The first incompatible CLI fixture reports 1.14.0 against an otherwise
valid approved create plan. This synthetic version tests refusal, without
claiming a result for a future release. The
[contract fixtures](../../tests/test_kind_just_plan_contract.py) also change
the show format, remove backend evidence, change only embedded lock bytes,
and submit plaintext and an extended envelope with matching checksums.
