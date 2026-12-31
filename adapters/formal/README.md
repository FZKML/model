# Formal results and refinement gaps (#30)

Answers: **what does this checker result establish for this code, and where does the argument stop?**

Nothing here starts a checker. Both versions of the receipt schema admit mock receipts only.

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

Sealing checks evidence chronology as well as payload integrity. A formal
conclusion cannot predate its statement, receipt, specification graph or
correspondence. A portfolio cannot predate its graph or any conclusion in it.

- **The level is lost** on: an admitted lemma, even if its name is allowed; an assumption outside the
  statement's list; an unchecked dependency; a timeout or `unknown`; a changed statement, proof or
  library lock; an unapproved checker version; an incomplete trusted base; a rejected recheck.
- **Transfer to code is blocked** on: changed code or specification text; a receipt for other code; a
  domain smaller than the specification's; a contradicted rule; a property the statement does not
  model; a missing, stale, rejected or self-made correspondence. The theorem itself still stands.
- Duplicate, inverted or undeclared search bounds are rejected. A reported counterexample
  needs every variable of the original statement, bounds inside its domain, and the negated query.
  A partial search can still be recorded as a bounded observation.

## What a theorem leaves open

Every conclusion says `certifies_implementation: false` and lists in `unresolved` what still lies between
the statement and a running program, with what would close each item:

| Obligation | Why it remains |
|---|---|
| `caller_respects_domain`, `caller_establishes_hypothesis` | The theorem speaks only about inputs that satisfy these. Something before the code has to refuse the others |
| `hypothesis_can_hold` | Without one satisfying value, the statement may be about nothing |
| `statement_describes_code`, later `review_counts` | A person has to argue it, and another has to accept it |
| `numbers_mean_the_same` | The statement and the code use different kinds of numbers |
| `specification_obligation`, `not_modeled` | Named by the specification graph or by the statement |
| `artifact_matches_source` | No checker here reads the compiled program |

`portfolio(conclusions, graph)` puts all conclusions side by side: the best result for each rule of the
specification, and for each file the properties that nobody has stated anything about. It has no total.
A result about an older text of a rule counts as `stale`. The portfolio retains
a usable counterexample by digest and reports `statement_refuted`. A bounded search for
that same statement no longer contributes a positive coverage entry. Evidence for a
different statement is tracked separately.

## Pinning the checker

Version 1.1.0 of the receipt records the bytes of the checker, its arguments and every file it read, by
role. A missing or different statement, proof, library lock or target leaves no theorem. A statement of
version 1.1.0 names the checker's bytes, since two builds can share a version. Older receipts are still
read, with the gaps `checker_build_not_recorded` and `inputs_not_recorded`.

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
  --commit 43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37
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

## For the formal methods reviewer

Input: the statement printed by `python3 -m formal`, the mock outputs in `tests/toy_formal.py` and the
format sources below.

1. Does the statement say what the specification rule says, over the same domain?
2. Is each mock output what the named tool really prints? Isabelle's is the least certain.
3. Which axioms may a proof of this statement use? The allow-list is a proposal by its author.
4. Is anything missing from `unresolved` that a theorem of this kind would leave open?

Before real receipts: an approved isolated worker, pinned bytes for each checker, one captured real
output for each tool compared with its adapter, and a new receipt version that admits `mock: false`.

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
