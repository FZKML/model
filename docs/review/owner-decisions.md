# Decisions only the owner can make

Each stops work that code cannot finish. Written by an engineering session: the recommendations are advice,
and nothing here has been decided. State: 2026-12-25; section 5 was read again on 2026-12-26.

## 1. Appoint the first independent reviewers

- **Blocks:** every `PASS` in this repository, and every level from L0 up.
- **Question:** who, for which domains, repositories and paths, until when?
- **Recommended:** start with two people. `governance` first, because the rules for all other reviews depend on
  it. Then `cryptography`, where Core already has a packet with nine questions.
- **Needed:** a real person under no account that wrote the code, proof of competence, and the
  [packet](packets/README.md) of the domain.
- **Not enough:** another AI session, or a second account of the same person.

## 2. Say who may appoint, and who may open requests

- **Blocks:** nothing outright. It decides how much a `PASS` is worth.
- **Question:** may the author of a change also appoint its reviewer, or open its review request?
- **Today:** both are possible. The result shows them under `separation`.
- **Recommended:** accept both while there is one maintainer, but never for `governance`. Forbid both once a
  second maintainer exists.

## 3. Measure the reference board

- **Blocks:** all physical evidence: gate G1 on hardware, the two isolation controls that need a board, and
  native measurements.
- **State:** a Supermicro X11SCL-IF was reported as arrived on 2026-12-23. Every measured field in
  `docs/hardware/reference-x86_64.md` of fzkml-os reads `pending`.
- **Steps for a person at the board:** run `tools/hardware/collect-machine-record.sh` from a Linux live USB,
  read the firmware settings, confirm the serial port at `0x3F8`, then follow `docs/hardware/lab-checklist.md`.
- **Decide first:** who the operator is, and who may check the record. They should be two people.
- **Watch for:** the vendor lists do not confirm the serial port address or AHCI mode. If the board fails one of
  the criteria, choose another before collecting evidence on it.

## 4. Record the emulator gate again

- **Blocks:** any current claim about the kernel on fzkml-os `main`.
- **State:** the seven G1 records are for kernel `7abffc7c`. The kernel has changed since, so they are out of
  date for `d08dab5e`. They are not signed.
- **Recommended:** keep one record per boot of the kernel's tests, not only of the suite. The guard page,
  stack overflow and write protection tests each need a boot of their own. CI runs them and keeps no record in
  Git, so two implemented isolation controls still read `UNKNOWN`.

## 5. Make the trusted unsafe review start, then list a signing key

- **Blocks:** any enforced review of unsafe code in fzkml-os.
- **State, read from GitHub on 2026-12-26:** the trusted `unsafe-review` check has never run. Every one of its 194
  `pull_request_target` runs since it reached `main` on 2026-12-23 ended as `startup_failure`, without a job.
- **Effect:** #168 of fzkml-os added 14 entries to the unsafe inventory and was merged without a label, review or
  signature. The advisory check said "not met", but it only reports, so it was green. The only required check is
  `ci-summary`.
- **First step:** open [one failed run](https://github.com/FZKML/fzkml-os/actions/runs/51849610511) and read
  its message, which the API does not return. The file is valid YAML, and the advisory workflow uses the same
  pinned checkout and starts. It is the only workflow using `pull_request_target`, so check whether the Actions
  settings of the repository or organization restrict that event. This is a guess, not a finding.
- **Then decide:** whose key goes in `governance/allowed_signers`, which lists none, and whether the check
  becomes required. Requiring it before it starts would block every merge.
- **Recommended:** list the key of the `rust_unsafe` reviewer, not only the maintainer's. A maintainer
  signature shows compliance, not independence.
- **Size of the work:** from `44a322f9` to `d08dab5e`, 96 of 185 unsafe sites need a new look. All are in
  `kernel/`.

## 6. Ask Core for negative vectors of the proof checks

- **Blocks:** a meaningful comparison of a native verifier.
- **State:** Core's published vectors contain no case that the credential, signature or proof check refuses. A
  verifier that skipped all three would pass.
- **Recommended:** one vector each for a wrong credential, a wrong signature and a wrong proof, and for the codes
  `envelope-context-mismatch`, `envelope-encoding` and `revoked-proof-key`. Core's owner has to publish them,
  because expected answers must not come from the implementation under test.

## 7. Move the OS to Core's current contract

- **Blocks:** nothing yet, since no native verifier exists.
- **State:** fzkml-os pins Core `780e723e`. At `43bece7c` the inputs are the same, but the envelope contract and
  the code registry have changed.
- **Question:** port against the old pin and move later, or move first?
- **Recommended:** move first. The OS's own rule asks for a maintainer review and a fresh baseline either way.
