# Synthetic source-to-answer practice (#242)

Run from the root of Model with its pinned test dependencies installed.

```sh
python3 -m benchmarks.protocol.source_replay --smoke
python3 -m benchmarks.protocol.source_replay > source-replay.json
python3 tools/run_tests.py test_source_replay
```

The manifest selects 60 pairs and 120 questions. Each pair changes one fact in
one synthetic file. The six-pair smoke suite covers the same paths. The source
builders pin the raw files and their commits. The oracle checks repository,
commit, tree, path, blob, lines and required evidence using the authored inputs,
independently of retrieval. The existing offline gateway runs with real synthetic
rights, a broker lease and mock transport. Its scripted arm quotes the provided
source passages. It receives no expected outcomes. The stale arm answers the older question from its prompt and reuses that reply
after the change. The incorrect arm supplies a quote absent from the source.
The abstaining arm returns an explicit refusal. All four provider arms use
identical limits.

The stable report retains all questions, even failures and ungraded support.
Retrieval-only results and quote checks are separate. A paired detection requires
both sides to match the oracle and differ in evidence or refusal. Latency uses
nearest-rank quantiles outside the stable digest and reports index/fixture setup
separately. Calls without recorded token usage stay visible in a separate count. Input digests identify the
synthetic corpus and policy without carrying source text or prompts. The
first-failure field describes an observed mismatch or an arm's rejection.
An intentional model refusal on a question with enough evidence is counted as a
generation failure and retained in the denominator.
Unauthorized disclosure is counted separately and fails the command.

The import control changes a Cargo revision pin, not actual Core or OS. With a
broken pin the retrieval engine identifies the unresolved import and returns the
pin declaration. On versions where the gateway still sends that declaration to
the mock, the runner records an evidence-selection gap. A real quote attached to
the wrong conclusion is explicitly unassessed on versions without typed support.
The fault tests also cover an omitted base, stale replies and grant withdrawal
after the transport has been called and before an answer is rendered.

The six templates produce correlated practice cases. The report therefore counts
zero independent samples for inference about a model. Cryptographic proof
verification, native execution, federated learning, privacy accounting and real
scientific replication are outside this source replay. The existing specialist
practice suite exercises related structured tasks separately. This report is
ineligible for training, independent evaluation and qualification.
