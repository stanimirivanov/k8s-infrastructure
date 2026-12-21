# Retired advisory model review

## TL;DR

- **Unqualified.** The pilot produced eight low-severity findings, none
  correct. Precision was 0/8 and recall was 0/4.
- The model made the same claim about a faulty UID guard and its correct
  counterpart. The result applies only to these eight synthetic excerpts,
  this prompt and this model.
- The harness no longer offers the check. Reading the evidence requires
  no model download. Retirement leaves locally staged assets untouched.

## Historical method

The evaluation was recorded on 2026-11-30. Revision [b25cdff18b2a3e05be005a43649ac663f1e44546](https://github.com/stanimirivanov/k8s-infrastructure/tree/b25cdff18b2a3e05be005a43649ac663f1e44546)
records the [original report](https://github.com/stanimirivanov/k8s-infrastructure/blob/b25cdff18b2a3e05be005a43649ac663f1e44546/docs/development/model-review-qualification.md),
[excerpts](https://github.com/stanimirivanov/k8s-infrastructure/blob/b25cdff18b2a3e05be005a43649ac663f1e44546/harness/model_review_cases.json)
and [prompt, inference settings and output validation](https://github.com/stanimirivanov/k8s-infrastructure/blob/b25cdff18b2a3e05be005a43649ac663f1e44546/harness/model_review.py).

The pilot used the Linux AMD64 CPU build of llama.cpp b12833 and
SmolLM2-360M-Instruct Q8_0 at model revision
`593b5a2e04c8f3e4ee880263f93e0bd2901ad47f`. It ran locally on two CPU
threads with seed 13, a 112-token output limit and a 24-second deadline
per excerpt. The run took about 12 seconds after staging and incurred
$0 in new service costs.

| File | SHA-256 |
|:--|:--|
| `llama-b12833-bin-ubuntu-x64.tar.gz` | `92627825b3d5bf50f47d140019bf71b3ba2bcfe67b6ff1b541fb9c49c31588cd` |
| Extracted `llama-completion` | `7119bef261611b26f326f7c4da4dc3fdeb7bb28e2faf1ec392bda7b21215ef52` |
| `smollm2-360m-instruct-q8_0.gguf` | `48ab3034d0dd401fbc721eb1df3217902fee7dab9078992d66431f09b7750201` |

## Manual scoring

The reviewer compared each finding with the expected rule and cited line.
A true positive required both a correct claim and supporting evidence.
An unsupported claim on a faulty excerpt counted as a false positive
and left the expected violation undetected.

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

## Decision

A05 rejected matching UIDs (`==`) and allowed a mismatch through to
`apply_manifests()`. A06 rejected mismatches (`!=`) as intended. The
model flagged the apply call on line 4 in both cases. It missed the
inverted comparison on line 2 of A05 and raised a false alarm on A06.

The pilot missed all four violations and flagged all four clean controls.
Structured output alone gave reviewers no reliable signal on this sample.
The opt-in check was retired. The deterministic PR, commit and scheduled
drift checks remain in place.
