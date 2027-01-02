# Literature catalogue (#15)

Answers: **does this published result carry over to this code?** A related paper is not a proof about
an implementation, so the default is no.

Code is in `src/literature/`, schemas in `schemas/literature/`. The catalogue holds metadata, never
full text. Everything in this repository's fixtures is invented.

## What is recorded

| Part | Holds |
|---|---|
| Work | The idea that versions share |
| Version | Title, authors, venue, date, DOI, URL, digest, method, assumptions, limitations, results and where each is stated |
| Notice | Correction, retraction, withdrawal, expression of concern or replacement (`superseded`), for a whole version or named results |
| Study | A reproduction (same material) or replication (new data) of one result |
| Link | One result, one exact place in code (repository, commit, path, blob, lines), and a comparison for each assumption |

Each version has one source class: `preprint`, `peer_reviewed`, `vendor_claim`, `internal_experiment`
or `independent_replication`. `peer_reviewed` needs the place where the venue says so. A preprint and
its journal version share a work but keep separate results, links and notices.

An assumption can also carry a `condition`: a quantity, a relation (`one_of`, `at_least`, `at_most`)
and exact values. Then the comparison must give the `observed` value from the code, and arithmetic
decides. A value can turn a stated match into `violated`. It never turns a doubt into a match.

When one version `disputes` a result of another, the result is blocked, unless the stated conditions
of the two cannot both hold (`separate`). Silence about a condition does not count as separate.

`check_citations` looks at each citation: relied on after a retraction, a newer version existed, no
location given, dated before what it cites, or an assumption of the cited result that was dropped.

## Proved, measured, repeated, asserted

Since catalogue 1.2.0 each result has a `field` (such as `privacy_accounting`) and a `nature`:

| `nature` | Stands on its own only if |
|---|---|
| `definition`, `theorem` | Nothing else is recorded against it |
| `machine_checked_theorem` | The digest of the checked proof is recorded |
| `measurement` | Somebody independent confirmed it |
| `assertion`, `conjecture` | Never |

`generated_explanation` is a source class for text that a model wrote. It never shows its result, whatever
nature somebody recorded. A result that relies on one that is not shown gets `relies_on_unshown`.

`survey(catalogue)` lists every result by field with these kinds apart, and each place where one field leans
on another, such as aggregation on a hardness conjecture.


## Editions and study evidence

Catalogue 1.3.0 distinguishes technical specifications as their own source class and requires
the artifact digest for that edition. A reproduction or replication names both artifact digests
and the specific result in the study report. A withdrawn or revised result, an earlier report, an
unmatched edition, or different recorded conditions leaves the study unavailable as evidence.
Notices about another result in the report do not change the pinned study. A copy of
the original artifact supplies no independent confirmation. The synthetic
`valid/catalogue-pinned-study.json` and `valid/transfer-pinned-study.json` fixtures
exercise the new catalogue and transfer formats.

Generated explanations and vendor claims cannot provide replication credit. A generated dispute is
preserved as an attributed citation without blocking the result. A current independent failed
study still contributes a negative outcome. The catalogue retains study records whose evidence is
unavailable. The older catalogue versions continue to load with their original report identifiers.

See the [capability and evidence map](evidence-boundaries.md) for the read-only Core references
and the boundaries of the conformance and formal records.

## Checklist

1. Does the version still stand? Check notices, later versions, sibling versions and every result it
   relies on.
2. Has someone read the whole version for assumptions?
3. Was the link found by reading code or by the author's statement? A matching title or a citation
   establishes nothing.
4. Does the code at the pinned commit still have the pinned blob?
5. For each assumption the result uses, what in the code matches it? Agreement without a place in the
   code is `unknown`.
6. Did anyone independent repeat it? A shared author or affiliation does not count.
7. Is there a rights decision for the exact file? Public access is not one.

Any reason found blocks the transfer. With none, the outcome is still `NO_DECISION` with
`review_missing`: acceptance needs the claim graph (#16) and an independent reviewer.

## Example of an unsupported transfer

The invented paper is replicated, reviewed and well cited. It still does not apply: it assumes
real-valued noise and the code draws integers. Fixture:
`tests/fixtures/literature/valid/transfer-violated-assumption.json`. A test keeps this copy current.

**version:preprint**, result `bound`, against `src/noise.rs` lines 1–3

| Assumption | Status | Why |
|---|---|---|
| Each input is used once. | unknown | Callers were not examined. |
| Noise is a real-valued Gaussian. | violated | The code draws integers, not reals. |

- Transferable: no
- Outcome: `NO_DECISION`
- Reasons: `assumption_unknown`, `assumption_violated`
- Reproduction: none. Replication: confirmed.
- Rights to use the text: not verified

## Reasons

| Reason | When |
|---|---|
| `source_withdrawn`, `source_corrected`, `source_contested` | A notice covers this result |
| `source_revised` | A later version drops or rewords the result, or an assumption under it |
| `source_superseded` | A notice names a replacement from another work |
| `result_disputed` | A standing version disputes this result and its conditions are not shown to be separate |
| `related_version_withdrawn` | Another version of the same work was pulled |
| `result_only_asserted`, `result_only_conjectured`, `generated_explanation_only` | The source does not show it |
| `proof_artifact_missing`, `measurement_not_repeated` | It says it does, and the proof or an independent run is missing |
| `relies_on_unshown` | One of the five above, for a result this one relies on |
| `relies_on_…` | One of the above, for a result this one relies on |
| `replication_failed`, `reproduction_failed` | An independent one failed, or the outcomes were mixed |
| `relies_on_failed_replication`, `relies_on_failed_reproduction` | The same, for a result this one relies on |
| `vendor_claim_only`, `no_implementation_evidence`, `assumptions_unlisted` | The source or link is too weak |
| `location_changed`, `location_missing` | The code is not what was read |
| `assumption_violated`, `assumption_unknown` | At least one assumption does not hold or was not shown to |

`Catalogue.downstream(version)` lists every version and link to reconsider after a notice:
what relies on it, other versions of the same work, and results whose replication it reports.

## Limits

- `nature` is what a person recorded after reading. A machine-checked proof is not checked again here.
- People are matched by name, person id and affiliation. Funding and friendship are not visible.
- Rewording an assumption or changing its structured condition counts as an edition change.
- Conditions are what a person typed in. Quantity names must match exactly to be compared.
- `check_citations` compares records. It does not check that a paper says what is recorded.
- Nothing is fetched. DOIs and URLs are recorded, not resolved.
- No private research register was read for this work.

Catalogue 1.4 adds mathematics, distributed computing and Rust systems fields.
An equation or algorithm location records its typed label in the existing
section, page and label reference. It stays bound to the exact edition and
artifact. A typed location labels the evidence, with no executable algorithm
or proof verdict implied. Transfer 1.3 preserves these fields and the older
catalogue and transfer versions remain readable.

`coverage(record, fields, versions=...)` reports counts by requested field,
source class, missing identity, edition pin and location, current cautions, and
recorded reproductions or replications. Supply only a legitimately accessed
catalogue and its current authorized edition roster. Missing fields mean
unobserved in that scope. Older unclassified records surface as a separate
count. The output contains no titles, excerpts, paths or document identifiers.
Keep private corpus counts inside the approved environment until reviewed.
For retrieval, use exact edition, source identity and occurrence pins and
revalidate live rights before accessing or releasing content.
