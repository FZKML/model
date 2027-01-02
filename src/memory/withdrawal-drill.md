# Cross-holder withdrawal drill (#243)

Run the synthetic integration against one live governance store and product ledger.

```bash
python3 tools/run_tests.py test_withdrawal_replay
PYTHONPATH=src:tests python3 -m withdrawal_replay_support
```

The fixture gives two principals separate decisions for the same source and also
admits an unrelated source. It uses real lexical and semantic services, an issued
context pack and its export path, a reviewed lesson and derived cache, a worker
replica, and the synthetic specialization adapter registry. Mutable rights are
rechecked before each search, vector use, context, export, and memory read.

It first withdraws only publication rights for the target. Retrieval, embeddings,
local context rendering, memory and synthetic adapter eligibility still work. In
a separate expiry check, the embedding grant ends and the retained vector is
removed when its reader next searches. Lexical retrieval remains available.

The authenticated global withdrawal commits a tombstone independently of cleanup.
Old contexts can no longer be rendered by the service. In-flight ranking and
export recheck authority before they publish. A disconnected replica is denied
and reports unknown retention until it reconnects. Restart opens a stale memory
backup and old retrieval and adapter snapshots. Recovery rereads current
governance, sweeps withdrawn copies, and invalidates adapter descendants. Exact
duplicate delivery returns the original epoch. An out-of-order new withdrawal is
covered by `test_memory_withdrawal_event`.

`admission.withdrawal_drill` records the opaque source, grant and event digests,
policy epoch, per-holder read results, and observable retained bytes. The local
memory purge counts remaining copies. The lexical byte count covers content and
the isolated semantic partition reports its estimated bytes, including overhead. Runtime measurements are outside
the sealed receipts so a second replay can match the terminal receipt exactly.
Already delivered text and externally held copies remain unknown. Synthetic
adapter invalidation withdraws eligibility and preserves the frozen baseline route.
The report grants no independent acceptance or physical erasure claim for an
unavailable holder.

The synthetic training plan names two exact source identities from the same
repository. Before the plan can be considered eligible, the drill holds live
`training` permission for both identities and checks the adapter lineage. A
withdrawal after planning fences the old plan and survives restart. A repository
tombstone reaches both descendants, while an operation-only withdrawal leaves
permitted retrieval available. The drill exercises eligibility only.

The CLI also emits the known dependency graph for the synthetic scenario. It
links the source and related training identity to opaque context, lesson,
cache, replica and adapter records. The graph describes the exercised holders.
The sealed receipts carry the observed read and purge states.
