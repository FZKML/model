# Mixed-domain public practice (#264)

From the repository root with its pinned test dependencies installed:

```sh
python3 -m benchmarks.protocol.cross_domain --smoke
python3 -m benchmarks.protocol.cross_domain > cross-domain-practice.json
python3 tools/run_tests.py test_cross_domain
```

The versioned manifest selects six templates with eight pairs each (96 tasks).
Every task asks for one coordinated release decision using a pinned Rust source
line, an encryption profile, a verifier scope, quorum, an exact weighted
federated update and an executable patch in the existing practice language.
Each pair changes one release fact. The six changes are a cap, encryption
profile, proof statement, number of available updates, weight, and source
withdrawal. The benchmark uses observed encryption and proof metadata supplied
by synthetic fixtures. It does not perform encryption or check a proof.

Inputs start with the #242 synthetic repositories and their exact commits.
The engineering query runs with the local-model destination and the policy
engine's retrieval and RAG decisions. Evidence is resolved against the pinned
file while those rights are held. The evaluator checks the result against the
authored bytes and has independent arithmetic and expected policy outcomes.
After withdrawal, the prompt contains no citation or text from that file.
Only canonical prompt bytes go to the responding function. The reference,
grading record and other arms' replies stay on the evaluator side. The stale
control deliberately reuses only its own previous generated output.

The code check runs a bounded sequence of allowed integer operations with the
existing practice interpreter over inputs 0–255. Arbitrary code, subprocesses,
and execution of Rust or Python text are outside this run. The report counts
end-to-end completion, executable patch correctness, exact arithmetic,
citations, abstention and critical release errors separately. An unchanged
arithmetic task measures retained performance across the pair. Each capability
also retains per-task losses and gains relative to the deterministic arm.
Absent responses stay in the task denominator. Inapplicable arithmetic and
patch checks for required refusals have smaller, explicit denominators.

The record is sealed with the common envelope. It contains aggregate counts and
input digests. Measurements outside the seal include p50/p95/p99 of response
plus grading, one-time source preparation and reply bytes. Model tokens,
hardware costs and runtime latency are unassessed. The unsafe and stale arms
are negative controls whose failures are retained. The command gates the
deterministic reference. There are six correlated public authoring templates
and zero independent samples, so there is no model-confidence interval.

## Held-out comparison handoff

The manifest records an **unapproved** proposal of a five-percentage-point
minimum cross-domain gain, zero loss per retained capability, and zero critical
failures. An owner must approve the margin, minimum independent families, and
measurement plan before inspecting held-out results. Run the predeclared
deterministic arm, approved baseline checkpoint with lexical/RAG/tools,
specialized unified checkpoint with identical tool access, and an alternative
approved portfolio on the same roster. Pin every model, tokenizer, template,
retriever, tool and host digest. Give the candidate and baseline the same task
bytes, permissions, token, latency, memory, and cost ceilings. Charge portfolio
handoffs and unsuccessful attempts inside those ceilings. Use matched,
family-level outcomes and report their uncertainty through the #172 comparison
interface. Missing grades, baselines, costs or mandatory controls stay
unassessed. A critical failure blocks advancement at any aggregate score.

The independent evaluator authors fresh, family-disjoint tasks and checkers,
screens them against these public templates and previous exposure, then
registers only those fresh tasks in #37 custody. Each public prompt carries the
existing development marker to prevent accidental blind registration. The
evaluator commits the exact task roster, arm identities and evaluator protocol
before generation. The generation runtime receives task prompts and authorized
evidence. Expected outcomes, canaries and item grades remain in custody.
Submit opaque family/task outcomes through the [#172 handoff](
https://github.com/FZKML/model/issues/264#issuecomment-8274008879), including exact
configuration and budget identities. Public reports and their task digests cannot
supply held-out observations. Independent acceptance remains `NOT_OBTAINED`.
