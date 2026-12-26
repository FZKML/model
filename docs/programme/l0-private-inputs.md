# Private inputs needed for L0

What only the owner can supply. **Do not put any of it in GitHub, not even in an issue or comment.** Answer in the private
folder and say here only that it is there.

No session has a connection to Google Drive. For P1 to P4, either give one session read-only access to that one folder, or
run the named function where the files are readable.

| Id | Input | Exactly what is needed | Who decides | Used by | Blocks |
|---|---|---|---|---|---|
| P1 | Historical research package | The original archive with its reported checksum. The list with 18 checksums. The nine original tables and their nine staged copies, 258 rows in total. The recovery notes with their revisions | Holder of the package | `recovery.compare_files`, `compare_tables`, `reconcile_agents` | #3 |
| P2 | Research folder | Its folder id for each scope: Core, OS, archive, shared CI, intelligence. An account that can read them and **cannot** open evaluator folders | Drive owner | `archive.walk`, `Inventory` | #7, #3 |
| P3 | Research register | See below | Register owner | `register.confirm`, `read_register`, `plan` | #4 |
| P4 | Historical threat matrix | The document and its revision | Holder of the matrix | Comparison with the [threat model](../security/threat-model.md) | #5 |
| P5 | People | A register owner, a rights owner, a source reviewer, a security owner, and reviewers from outside for the domains in #6. Say who controls each account | Programme owner | Enrolment, #6 | All of L0 |

## Questions about the history (P1)

1. Which exact revision does each of the labels C9, C10, O8 and S1 name?
2. Which record holds the Gemini 01 correction?
3. Which namespace do the Perplexity 01 records belong to?
4. Does any original state a wave for Agent 02, Agent 03, Gemini or Perplexity? If not, it stays unstated.

## The register (P3)

1. Which one is authoritative? Name its id. If there are several candidates, say which are not.
2. Which version did you look at?
3. The names of all 28 tabs, exactly as written.
4. For each of the nine tables: its tab, its key column and all its columns. 19 for resources, 10 for evidence, and which
   evidence column names the resource.
5. Known old keys and the key each one became.
6. A signed confirmation of exactly this layout. It lasts at most 30 days.

A confirmation allows a dry run. **Writing to the register needs a separate, explicit authorization**, and an agreed time in
which nobody edits it.

## Safe defaults until then

Nothing is assumed. Without P1 the history stays `NO_DECISION`. Without P3 every import plan is blocked. Without P5 nothing
can pass. No register is created, no wave is assigned, and no evaluator file is opened.
