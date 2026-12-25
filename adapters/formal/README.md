# Formal results and refinement gaps (#30)

Answers: **what does this checker result establish for this code, and where does the argument stop?**

Nothing here starts a checker. Version 1.0.0 of the receipt schema admits mock receipts only.

## Four different things

| Level | Means | From |
|---|---|---|
| `unchecked_suggestion` | Somebody, or a model, wrote a statement or proof. No checker read it | any tool, `not_run` |
| `bounded_search` | A solver found no counterexample in the values it searched | SMT |
| `checked_theorem` | The checker accepted this statement, under the listed assumptions and trusted base | Lean, Rocq, Isabelle (`kernel`), Verus (`solver`) |
| Correspondence | A person argued that the statement describes this code, and somebody else reviewed it | never from a checker |

Correspondence is a separate record. The highest state here is `review_cited`, and the highest
`transfer` is `awaiting_review_confirmation`. Whether that review counts is for #6 and #24 to
decide. Sealed conclusions are `FAIL` for a usable counterexample, otherwise `NO_DECISION`.

## What invalidates what

- **The level is lost** on: an admitted lemma, even if its name is allowed; an assumption outside the
  statement's list; an unchecked dependency; a timeout or `unknown`; a changed statement, proof or
  library lock; an unapproved checker version; an incomplete trusted base; a rejected recheck.
- **Transfer to code is blocked** on: changed code or specification text; a receipt for other code; a
  domain smaller than the specification's; a contradicted rule; a property the statement does not
  model; a missing, stale, rejected or self-made correspondence. The theorem itself still stands.
- A counterexample from outside the domain, or to a query that was not negated, refutes nothing.

## What each adapter reads

| Tool | Text | What the tool does not say |
|---|---|---|
| Lean | `#print axioms NAME` | Shows `sorryAx` and native evaluation. Its audit can miss axioms used through `@[csimp]` |
| Rocq | `Print Assumptions NAME.` | Does not repeat the name. An admitted lemma looks like any axiom |
| Isabelle | `thm_oracles NAME` | Lists oracles, not axiomatizations |
| Verus | the `verification results::` line | Counts `assume`, `admit` and `external_body` as verified |
| SMT | one `check-sat` answer | Neither the encoding nor extra assertions |

For the last three, somebody has to list the assumptions from the source (`declared=`). Without that
list there is no theorem. Text in any other shape is an `error`.

## Trace of one finite property

```bash
PYTHONPATH=src:adapters python3 -m formal --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

*For all `w` and `x` in [-32, 32], `RNE(w*x/16)` lies in [-64, 64].* The specification, reference,
Rust and constraint sites are linked. The trace stops here:

1. `checker`: no checker has read the statement.
2. `restatement_matches_circuit` is open. Core checks a Python restatement of the rounding
   constraints. Nobody has established that it equals `proof.rs`.
3. `independent_review` is open.
4. There is no correspondence record, and the compiled artifact is not modelled.

The statement uses unbounded integers and the target is a constraint system over a field, so
wraparound is listed as not modelled.

## Limits

- The output shapes follow public documentation and were not captured from installed tools. The
  Isabelle shape is the least certain: no page confirming it was found. An adapter must be checked
  against real output before a schema version admits real receipts.
- An adapter cannot detect an output that somebody altered. Collection belongs to #21.
- Statement, allow-list and mocks have one author. The definition of done asks for *reviewed* mock
  receipts. That review has not happened.
- The private research reference R3-01 was not available. Nothing here is based on it.

Format sources: [Lean, validating proofs](https://lean-lang.org/doc/reference/4.30.0/ValidatingProofs/),
[Lean `@[csimp]` report](https://leanprover-community.github.io/archive/stream/270676-lean4/topic/Axioms.20used.20by.20csimp.20are.20not.20reported.html),
[Verus, trusted components](https://verus-lang.github.io/verus/guide/tcb.html),
[cvc5, solver outputs](https://cvc5.github.io/tutorials/beginners/outputs.html).
