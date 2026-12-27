# Review packets (#6)

One packet for each of the 13 review domains, all of them unfilled. **A packet prepares a review. It is not
one, and it appoints nobody.** Its author is a session of the person who wrote the code, so its questions
may miss what the author missed. A reviewer may, and should, ask others.

| Packet | Main obstacle besides the missing reviewer |
|---|---|
| [arithmetic](arithmetic.md) | No native verifier to compare |
| [ci_security](ci_security.md) | 9 of 12 controls not assessed |
| [cryptography](cryptography.md) | Core publishes no vector that a proof check refuses |
| [evaluation](evaluation.md) | No benchmark task exists |
| [governance](governance.md) | One person controls every role today |
| [hardware](hardware.md) | No record from a physical board |
| [kernel](kernel.md) | Most of the isolation design has no code yet |
| [machine_learning](machine_learning.md) | No model approved or run |
| [privacy](privacy.md) | No observation of a real process |
| [provenance](provenance.md) | Research register not located |
| [rights](rights.md) | No rights decision for any model or dataset |
| [rust_unsafe](rust_unsafe.md) | No signing key listed in the OS repository |
| [software](software.md) | |

## For the owner

1. Choose a person who controls none of the accounts that wrote the code, and check their competence for the
   domain. An AI session, or a second account of the same person, does not qualify.
2. Record the appointment with its domains, repositories, paths and end date.
3. Have someone other than the reviewer open the request, with the packet's commits and paths.

## For the reviewer

1. Declare conflicts first. With one, you can only abstain.
2. See what changed since the packet, and ask for a new request if it matters:

   ```bash
   git diff --stat COMMIT origin/main -- PATH
   ```

3. Work through the question. Run the commands yourself. A pasted result is not evidence.
4. Return `PASS`, `FAIL` or `NO_DECISION` for the exact commit, the paths you read, and the digests of the
   evidence you read. For each finding: where it is, how to reproduce it, and what it breaks.

A later commit needs a new look. Partial work is welcome: name the paths you read, and the rest stays
uncovered.
