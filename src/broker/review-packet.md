# Review packet: task broker (#20)

**No reviewer is appointed, and no review has taken place.** This was written by a session of the author,
to save a reviewer time. Its questions may miss what the author missed, so please ask others.
General procedure: [docs/review](../../docs/review/packets/README.md).

## The decision

**Can an agent get, keep, widen or reuse permission that governance did not give it, or can two agents write
to the same path at once?** Answer `PASS`, `FAIL` or `NO_DECISION` for the exact commit below.

`PASS` means: the broker decides correctly, and other modules may rely on its decisions. It does not allow
real execution, because the broker confines nothing (#21, #22).

| | |
|---|---|
| Repository | FZKML/model |
| Commit | `acc5e6ea307e62b8ac4efe7b05cec4db815f6caf` |
| Domains | `governance` for `src/broker/`; `software` for `schemas/task/` and `tests/` |
| Reviewer | Someone who controls none of the accounts that wrote this. Authorization design, SQLite transactions, Python |
| Size | About 800 lines of code and 1,000 lines of tests. Allow a day |

## Read in this order

1. [README](README.md): the rules, the states and the known limits.
2. [`scope.py`](scope.py): rules without state. Short, and everything else relies on it.
3. [`broker.py`](broker.py): `acquire`, `authorize`, `redeem`, then `_ended`, which decides whether a lease is in force.
4. `alive`, `settle` and the writer check in `_admissible`: newest code, and the least examined.
5. `src/trust_boundary/gate.py` and `authority.py`: signatures and capabilities. The broker trusts them. They are
   not part of this review.

## Claims to check

| # | Claim | Code | Test |
|---|---|---|---|
| 1 | A proposal grants nothing, whoever signs it | `acquire` | `test_a_proposal_grants_nothing` |
| 2 | An approval covers one exact proposal, once | `_bound`, `_grant` | `test_approval_covers_one_exact_proposal`, `test_replayed_grant` |
| 3 | One writer per path, also in a race and across spellings | `_admissible`, `overlap` | `test_concurrent_writers`, `test_overlap` |
| 4 | An action stays inside paths, operations and budget | `_permit`, `_short` | `test_path_escape`, `test_exhausted_budget_ends_the_lease` |
| 5 | A decision is used once, for the same thing, on the current commit | `redeem` | `test_once_for_the_same_thing`, `test_a_moved_base_stops_a_write_that_was_already_allowed` |
| 6 | A child is never wider than its parent and ends with it | `check_child`, `_end` | `test_child_is_never_wider`, `test_cancel_revokes_children` |
| 7 | Revoking anything a lease rests on ends it at once | `_basis_revoked` | `test_revoking_anything_a_lease_rests_on_ends_it` |
| 8 | Author and reviewer of a task are never on one side | `_admissible` | `test_duties_are_separate`, `test_an_agent_with_a_new_role_cannot_review_its_own_task` |
| 9 | A silent executor loses its permission and cannot resume | `alive`, `_ended` | `test_a_silent_executor_loses_its_permission` |
| 10 | Nobody writes to a path until the last tracked executor stopped, or governance said so | `_admissible`, `settle` | `test_the_next_writer_waits_until_the_old_executor_stopped`, `test_expiry_does_not_free_the_paths`, `test_one_writer_at_any_time` |
| 11 | A crash loses permission, never gains it | `acquire`, `_record` | `test_a_crash_before_the_receipt_leaves_no_permission`, `test_reassignment_after_a_crash` |
| 12 | Text in a document cannot authorize anything | `authorize` | `test_instructions_in_retrieved_text` |
| 13 | The audit shows every amount taken without a receipt, and no path | `audit` | `test_a_missing_receipt_shows`, `test_a_whole_task` |

## Try to break it

The author's tests cannot find what the author did not think of. Suggestions:

- Race `acquire`, `redeem`, `settle` and `sweep` from several processes, not threads, on one pair of files.
- Kill the process between the two SQLite files: state is in the governance store, receipts in the ledger.
- Move the clock backwards, or give each caller a slightly different one. The caller supplies the time.
- Look for a path that `overlap` calls different and a real file system calls the same.
- Report `settle` while the executor still runs. The broker believes it. Is that acceptable to the callers?
- Hold a path as long as possible without being allowed to: silence, children, pending leases.
- Remove a check from `broker.py` and see whether a test fails.

## Reproduce

```bash
git checkout acc5e6ea307e62b8ac4efe7b05cec4db815f6caf
python3 -m pip install --require-hashes -r requirements.txt
python3 tools/run_tests.py test_broker test_broker_execution test_broker_agents
```

Expect 77 tests, in about a minute. The full check, `python3 tools/check.py`, takes several minutes.

## What the author found

These are claims to repeat, not evidence to rely on.

| Check | Result |
|---|---|
| Full check on a clean checkout of the commit | 189 schemas, 436 fixtures, 1,847 tests, all passed. Python 3.13, Linux |
| Injected defects: each condition in `broker.py` and `scope.py` switched off, one at a time | 145 injected, 143 caught. `broker.py` was tested one commit earlier; only a query was added since |
| The two not caught | `scope.py` line 31 and the write-mode clause in `check_child`. A later rule gives the same answer in both cases. Please confirm |
| Six random stories of 150 events with four agents, crashes and restarts | No replaced writer wrote again, every amount had a receipt, all paths were free at the end |

Not tested: more than one host, sustained load, a full disk, a corrupted database, and any real agent.

## Accept only if

1. For at least five claims of your choice, you broke the code and a test failed.
2. You tried the race and the crash between the two files, and no permission appeared.
3. You accept the limits below for the use you have in mind, or name the ones that must go first.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits that matter most

- It confines nothing. An executor that ignores its ceiling is noticed only if it says so.
- Time and current commit come from the caller. A wrong clock extends or shortens every lease.
- Executors that do not use `tracked=True` are not noticed when they crash.
- `confirm_stopped` lets governance free the paths of an executor that nobody saw stop. Nothing checks that word.
- HMAC keys stand in for signatures, and one process holds them all.
- Duties are compared per task name. Splitting one job over two names defeats this.
- One SQLite pair on one host.

## How to answer

Give the outcome, the commit, the files you read, whether you or your employer have any tie to the author,
and for each finding: where it is, how to reproduce it, and what it breaks. A comment on #20 is enough to begin.
It counts for qualification only after the owner has appointed you and the decision is in the reviewer
register (`src/reviewer/`). A later change to these paths needs a new look:

```bash
git diff --stat acc5e6ea307e62b8ac4efe7b05cec4db815f6caf origin/main -- src/broker schemas/task
```
