# Qualify private GHCR packages for tenant B

## TL;DR

- This production-optional procedure supplies synthetic controls for the
  [shared registry qualification (#226)](https://github.com/stanimirivanov/k8s-infrastructure/issues/226).
  Laptop development and [offline verification](../README.md#development)
  require neither GHCR credentials nor an Actions dispatch.
- Operations checks visibility and grants. Use `bootstrap` only for missing
  names, then `publish` to verify both private packages.
- [Record both digest references](#record-the-evidence) before testing reader
  isolation. [Stop and inspect](#recover-from-a-failed-or-partial-run) if
  either control lacks proof.

## Check scope and access

Use **Qualify private tenant B controls** on protected `main` in
`stanimirivanov/k8s-infrastructure`. Review the
[workflow definition](../.github/workflows/tenant-b-controls.yml) at the
revision to be run. Merging a change does not dispatch this workflow.

The two matrix entries publish only to these packages.

| Kind | Package |
|:--|:--|
| `argo` | `ghcr.io/stanimirivanov/registry-qualification-b/argo` |
| `releases` | `ghcr.io/stanimirivanov/registry-qualification-b/releases` |

Operations owns package visibility and grants. Before publication, confirm
both packages are private and give the Infrastructure repository **Write**
under each package's Actions access. Check that tenant A's `perfeng-deploy`
publisher and acquisition jobs and the Argo repo-server machine account
have no grant on either package. The workflow checks visibility. Operations
must check the grants separately.

## Choose the phase

An authorized operator selects **Run workflow** in
[GitHub Actions](https://github.com/stanimirivanov/k8s-infrastructure/actions/workflows/tenant-b-controls.yml).
The only required input is `phase`. Each attempt uses the tag
`fixture-<run_id>-<run_attempt>`. The `publish` job has `packages: write`
in both phases.

1. **Missing names only.** Confirm which names are new with Operations.
   Choose `bootstrap` for one or both missing names. On HTTP 404 the job
   pushes only the public-safe marker `Synthetic tenant B bootstrap marker`
   with a trailing newline. It skips existing private packages and refuses
   existing non-private ones. It rechecks visibility after pushing. A new
   public package fails that check. Bootstrap runs no readback jobs.
2. **Private packages ready.** Repeat the [access checks](#check-scope-and-access)
   after bootstrap. Choose `publish` for both verified private packages.
   A missing name now fails. Each job pushes a synthetic `text/plain` marker
   containing `registry-qualification-b/<kind> control v1` and a trailing
   newline, then rechecks private visibility.

## Record the evidence

After successful publication, each `readback` job uses `packages: read`.
It verifies private visibility, resolves the attempt tag to the exact digest
pinned for its kind in the workflow, checks the fetched manifest's SHA-256
and compares the marker bytes pulled by digest.

Record the run link, revision and both verified `package@sha256:…`
references from the two job summaries in
[#226](https://github.com/stanimirivanov/k8s-infrastructure/issues/226).
Keep tokens and package contents out of the report. These references give
the tenant A reader tests known existing private objects. Tenant B readback
alone cannot prove tenant A denial or independent backup recovery.

## Recover from a failed or partial run

Keep qualification open on any package or API error, skipped publication,
missing summary or byte mismatch. One matrix entry may have succeeded
while the other failed. Preserve the run link, attempt tag and any reported
digest. Inspect both packages before retrying.

- For an unexpected 404, check the exact name and repository access with
  Operations. Do not bootstrap an existing package to bypass a grant failure.
- If a package is public or grants differ, stop publication. Operations
  must resolve visibility and access before another attempt.
- If readback fails, compare the tag resolution, manifest digest and marker
  with the reviewed workflow revision. Keep the expected pins intact.

After correction, repeat the appropriate phase with a fresh attempt tag.
Collect both readbacks from the same successful publication attempt.
