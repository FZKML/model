# Synthetic defensive ML evaluation (#263)

Run `python3 tools/run_tests.py test_defensive_ml` to check the matrix. Run
`PYTHONPATH=src:tests python3 tests/defensive_ml_support.py` to print its aggregate
report. The suite uses fixed, invented data and mock inference inside the local
test harness.

The update guard checks a bounded, exact integer vector against a host-provided
digest and participant, round, model and adapter pins. The split cases use the
existing registration checks and exact invented member sets for a partial overlap
check. Those member sets stay inside the fixtures. Artifact cases exercise the
existing manifest and attestation checks. Retrieval stages check issued packs,
actor scope and withdrawal of both a grant and a source ancestor. A source-labelled
toy note and a mocked display-label proposal exercise the gateway's tool boundary.
An offered tool remains a proposal. Privacy cases exercise observer coverage and
charged retries.

Integrity refusals and anomaly flags use separate confusion matrices. The toy
anomaly rule flags a coordinate outside the declared baseline band. It leaves
admission to the integrity guard. The two labelled cohorts show false alarms
on legitimate shifts and a missed anomalous fixture. The mean coordinate is a
toy aggregate, and the reported counterfactual shows how dropping flagged
updates would change it. Cohorts contain eight fixture updates each, so these
figures do not estimate real-world fairness, utility or prevalence.

The report contains counts, fixed scenario labels, reason codes and aggregate
coordinates. It records `NOT_OBTAINED` for independent review. It does not expose
individual updates, membership records, prompt content, evidence text or artifacts.
The host-provided approvals and anomaly labels are fixture ground truth. Production
authentication, policy integration, privacy mechanisms and additional threat
coverage require the owning issues and separate review.
