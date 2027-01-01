# Specialist paired practice diagnostics

The offline specialist report counts changed-input pairs and misleading-note variants from the
existing public practice generator. It groups by slice, seed and input pair. Plain and noted variants
belong to one input family. Pair success requires both members to meet every applicable measure,
including entity or claim identity, required evidence, citations and correct abstention. The report
counts incomplete pairs explicitly and reports note regressions and recoveries against the matching
plain case. These are development diagnostics with independent acceptance at NOT_OBTAINED.

Every arm sees the same prompts, byte budget and time limit. Duplicate slice declarations and invalid
budgets are refused before any arm is called. Malformed timings count as invalid replies and contribute
to missing timing counts. Valid reported latencies are summarized separately from actual harness wall time.

Run the standalone 12-slice report with:

```bash
PYTHONPATH=src python3 -m scorecard.specialist_report --seed 163 --cases-per-slice 20
```

For the six original slices, `suite(163, 20)` and `suite(163, 200)` produce 120 and 1,200 cases.
Pass them to `compare(..., diagnostics=True)` with the deterministic reference and scripted control arms.
Keep source-to-gateway replay in #242 and mixed-domain benchmark construction in #264.
