# Specification graph (#14)

Answers: **where is this rule stated, which code repeats it, and what is still unproved?**

```bash
PYTHONPATH=src python3 -m spec_graph trace rounding --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

`report` lists every gap. `--since OID` keeps the mappings made at an older commit.
`impact --since OID` lists each rule touched between two commits: the cause, the old and new value,
the places to read again, its obligations, and whether the contract kept its version. `obligations`
lists obligations that were added, removed or reworded. It also reports changed dependency bytes,
changed discharge evidence or method, and changes to either end of a mapping. A changed test can
make the old obligation mapping stale even when the obligation and its normative rule kept their
text. An unreadable normative premise leaves an obligation open when no discharge is present and
stale when a discharge is still listed. With
`--symbols` it also names the code symbols around those places and what refers to them (#13).

## How a fact gets in

Each rule in `core.py` is a pattern that must match exactly once in one file at one commit. The value
is parsed from the matched text. No match, several matches or text it cannot interpret becomes an
`unknown` node. An edge is drawn only where code states the same value as the specification, and it
pins the digests of both ends.

| Status | Means | Does not mean |
|---|---|---|
| `linked` | Every required place states the same fact | The code is correct, or a test was run |
| `unknown` | A required place was not found | It does not exist |
| `stale` | Either end changed since the mapping was made | It is wrong |
| `contradicted` | Two live places state different values | Which one is right |

Obligations are `open`, `stale`, or name the strongest thing **present in the source**: an argument, a
sampled test or an exhaustive test. Presence is not a result. A sealed trace is always `NO_DECISION`.
A named premise without a normative rule appears as a `not_modelled` gap. A discharge remains stale
while that dependency is unknown, even when its test still exists.

A fresh build cannot tell that a rule changed in the specification and in the code together, because
both texts agree again. `carry(old, new)` keeps the old pins, so those mappings stay stale until
someone accepts a fresh build. A contract whose bytes changed voids all of its mappings.

### A version that did not move

Between Core `38fb1d0a4498fae70a215dbed9ae0c3c1ca2487a` and `43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf`
the file of `sensitivity-pilot-a1-v1` changed under the same version. `impact` reports it as
`edited_in_place` and marks its mappings stale. A reader who compares versions only would miss it.

## One trace, end to end

`fzknum:json/rounding` at Core `43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf`:

| Slot | Place | Text |
|---|---|---|
| Rule | `specs/numeric-contract-v1.json:12` | exact half-way ties choose even integer |
| Reference | `reference/numeric.py:61` | `round(Fraction(numerator, sum(counts)))` |
| Implementation | `crates/fzkml-core/src/lib.rs:109` | `2 * r > d \|\| (2 * r == d && q.rem_euclid(2) == 1)` |
| Constraint | `crates/fzkml-core/src/proof.rs:96` | `greater \| (equal & parity)` |
| Tests | `numeric_vectors.rs:35`, `numeric_whole_domain.rs:94` and `:136`, `tests/test_numeric_domain.py:69` | |

Reviewer: open each line, confirm that the text has the stated meaning, and confirm that Python's
`round` on a `Fraction` breaks ties to even. The table `_MODES` in `core.py` is where that reading of
the text is recorded, and it is the part most in need of a second person.

## What is not covered at that commit

25 of 47 rules are linked, also at `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37`. The other 22 are unknown:

- `fzknum` `field.modulus`: the Rust value comes from the `ark-bn254` library, so no line states it.
- `fzknum` `field.domain_bytes` and `public_input_order`: no Python reference states them.
- `fzknum` `residual.range`: the constraint is there. No mapped test exercises that bound.
- `fzk-private`: byte lengths, public field count and the numeric contract link lack a reference, a
  test or a constant in the host code.
- `sensitivity-pilot-a1`: a reference calculation that is not in the runtime. Four records state the
  same sensitivity, and they agree.
- `protected-aggregation` `aggregate.rounding`: no constraint. The proved relation covers each local
  step. Python and Rust round the released average, but no proof covers that division.
- `protected-aggregation` `context_scalar.bytes`, `generator.tag`, `key_epoch.first`,
  `relation.tag`, `data.packing`: no Python reference states them. For the first two no mapped test
  does either. `numeric_contract` names another contract and has no mapping at all.
- `m0-relation` rounds ties **up**. `fzknum` rounds ties to even. They are different contracts, so
  this is not a contradiction, and evidence for one says nothing about the other.

Open obligations: independent review, whether the Python restatement of the rounding constraints
equals the Rust constraints, commitment binding, the sensitivity derivation, a proof of the aggregate
division, and that nobody knows the relation between the two commitment generators.

## Limits

- `unknown` can mean that the table in `core.py` has no rule for a place that does exist.
- Patterns read text, not meaning. Dead code or a comment with the same text would match.
- Only the listed contracts are read, and only the facts that `core.py` names in them. The superseded
  `aggregation-v1` is not read.
- The private research reference R3-01 was not available. Nothing here is based on it.
