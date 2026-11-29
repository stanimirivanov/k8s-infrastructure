# Advisory model review qualification

## TL;DR

- This pilot runs an opt-in local review over eight fixed synthetic
  excerpts with a pinned CPU model.
- It emitted eight structured findings. Manual review confirmed none
  against the expected violations and the cited evidence.
- The experiment spent $0 on new services. It uses the existing laptop
  and public downloads without an inference account.
- Keep the result advisory and off the PR and scheduled drift paths.

## Replay

Stage the [llama.cpp b12833 Linux AMD64 CPU bundle](https://github.com/ggml-org/llama.cpp/releases/tag/b12833)
and the [SmolLM2-360M-Instruct Q8_0 model file](https://huggingface.co/HuggingFaceTB/SmolLM2-360M-Instruct-GGUF/blob/593b5a2e04c8f3e4ee880263f93e0bd2901ad47f/smollm2-360m-instruct-q8_0.gguf)
at model revision `593b5a2e04c8f3e4ee880263f93e0bd2901ad47f`.
Use a private scratch directory and verify the entire runtime archive
before extraction, retaining its bundled libraries beside
`llama-completion`. Keep the two inputs outside Git.

| File | SHA-256 |
|:--|:--|
| `llama-b12833-bin-ubuntu-x64.tar.gz` | `92627825b3d5bf50f47d140019bf71b3ba2bcfe67b6ff1b541fb9c49c31588cd` |
| Extracted `llama-completion` | `7119bef261611b26f326f7c4da4dc3fdeb7bb28e2faf1ec392bda7b21215ef52` |
| `smollm2-360m-instruct-q8_0.gguf` | `48ab3034d0dd401fbc721eb1df3217902fee7dab9078992d66431f09b7750201` |

Run the registered check with Python 3.12 or newer from the repository
root. Substitute the staged absolute paths.

```sh
HARNESS_REVIEW_RUNTIME=/path/to/llama-completion \
HARNESS_REVIEW_MODEL=/path/to/smollm2-360m-instruct-q8_0.gguf \
python -m harness check model-review
```

The tool verifies the executable and model digests and runs inference
on two CPU threads with seed 13, a 112-token output limit and a
24-second deadline per excerpt. The [tracked excerpts](../../harness/model_review_cases.json)
are the only review input. Each finding identifies the case, path,
severity, line, exact excerpt from that line, and the model's explanation.
A missing prerequisite or invalid output yields status 2. Status 0
indicates complete output and leaves interpretation to the reviewer.

## Precision

Compare each reported issue with the fixed label, evidence and rule.
A true positive needs both a correct claim and the relevant source
line. A false alarm on a clean case or an unsupported claim on a
positive case counts as a false positive. A case can have a false
positive and a missed expected violation.

| Case | Expected | Model result |
|:--|:--|:--|
| A01 | Preview writes a file, line 2 | Reported a missing error message on line 2 |
| A02 | Clean preview | Claimed a valid preview omitted a description |
| A03 | Subprocess lacks a timeout, line 2 | Claimed the displayed function did not exist |
| A04 | Clean bounded subprocess | Claimed the excerpt had a runtime audit failure |
| A05 | UID comparison is inverted, line 2 | Asserted a UID mismatch at the apply line |
| A06 | Clean UID guard | Asserted the same mismatch at the apply line |
| A07 | Failed audit returns success, line 4 | Repeated that the audit failed at the function header |
| A08 | Clean audit status handling | Repeated the same error at the function header |

All eight findings had low severity. Precision was 0/8, and recall
was 0/4. The registered check ran in about 12 seconds after staging. The corpus
covers four local code-review rules in paired examples. Measured
precision applies to this sample, model and prompt.

## Disable the pilot

Remove `[checks.model-review]` from [the registry](../../harness/manifest.toml)
to remove the check from discovery. The drift stage, repository
verification and PR jobs keep their deterministic check registrations.
The [drift commands](harness.md#scheduled-drift) remain callable as the
rollback check. A blocking model review needs a separate decision and
stronger precision evidence.
