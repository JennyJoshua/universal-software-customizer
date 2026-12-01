# Stage 1 — local runner separation prototype

**Status:** Protocol-v2 signed-submission broker implemented and tested in ephemeral Linux CI.
**Current scope:** Synthetic job metadata and broker-owned state only. The broker does not execute builds, contact Docker, fetch or receive source, export artifacts, or release/deploy.

## Implemented batches

1. **Strict bounded protocol (PR #87; CI #319):** bounded UTF-8 JSON, duplicate-key rejection, exact field sets, protocol-version checks, fixed operation set, digest/profile/image/policy/expiry binding, and explicit no-release semantics. No shell commands, host paths, environment variables, Docker flags, or publishing instructions are accepted.
2. **Unix socket broker/client (PR #88; CI #330):** Linux SO_PEERCRED, per-operation UID authorization, bounded requests/connections/jobs, indistinguishable unknown/unauthorized job responses, and no execution interface.
3. **Separate service identities (PR #89; CI #338):** ephemeral Linux tests verify runner/control-plane separation, restricted socket access, protected runner state, denial of unauthorized same-group UIDs, and absence of Docker-group/socket access.
4. **Durable broker-owned state (PR #91; CI #342; crash follow-up PR #93; CI #349):** private runner-owned SQLite state, unique request/approval records, transactional replay checks, restart recovery, corruption handling, and rollback tests.
5. **Service lifecycle examples (PR #95; CI #355):** fixed-argument foreground CLI, graceful SIGTERM/SIGINT handling, guarded systemd example, and host-provisioning runbook. CI uses temporary identities; no permanent host accounts or systemd unit have been installed.
6. **Approval contract and verifier (PR #96; PR #99; CI #364 and #367):** Ed25519 canonical job-bound approval contract and fixed-path OpenSSL verifier with key-file checks, requester UID binding, bounded verification, temporary-file cleanup, and synthetic tests.
7. **Broker signed-approval integration (PR #100; PR #101; CI #369, #371, #373):** durable unique nonce ledger; protocol-v2 signed submissions only; unsigned protocol-v1 submit rejected; signature, configured key fingerprint, bounded expiry, and exact SO_PEERCRED requester UID verified; job plus request/approval/nonce replay records committed atomically. Protocol-v1 status/cancel/result operations remain supported.
8. **Protocol and storage resilience (PR #102; CI #375; PR #103; CI #377):** deterministic bounded protocol fuzzing for malformed/randomized JSON, recursion, type mutations, unknown fields, downgrade and canonical-payload tampering; broker process-death transaction rollback, simulated SQLite page exhaustion, and online backup/restore.
9. **Documentation and signed-field binding (PR #105; CI #379; PR #106; CI #381):** corrected operational/security documentation and real-Ed25519 mutation tests for every mutable signed field, including rejection of unsupported policy-version changes.
10. **Independent-review preparation (PR #107):** reviewer brief covering target revision, source/workflow inventory, evidence, trust assumptions, limitations, attack scenarios, and required report.

## What the evidence establishes — and does not establish

- CI uses ephemeral identities, synthetic keys and synthetic job metadata. Passing CI is not an external security assessment.
- Abrupt process termination during an uncommitted transaction, simulated database page exhaustion, and backup/restore are tested. Actual host power loss, storage-device failure, and fsync-error injection are not.
- Protocol fuzzing is deterministic and bounded; it is not exhaustive fuzzing or a formal protocol proof.
- The Ed25519 signature proves only that the configured key signed the canonical payload. It does not prove human consent, reviewer identity, or sound approval-authority governance.
- The systemd unit and host-provisioning instructions are examples only. Dedicated-host installation/validation has not been performed.
- Same-host account separation does not protect against host root, kernel compromise, or a privileged administrator.
- The broker is not connected to Docker/build execution and has no customer-source pathway.

## Remaining Stage 1 gates

- [ ] Actual host power-loss, storage-device and fsync-error testing in a separately approved disposable test environment.
- [ ] Retention-expiry and cleanup-failure semantics, tests and operator procedures.
- [ ] Long-duration broker stress and resource-bound validation.
- [ ] Dedicated-host systemd provisioning/lifecycle validation, only after separate explicit host approval.
- [ ] Authenticated human-consent workflow and approval-authority governance, including identity, key custody, rotation, revocation and emergency disablement.
- [ ] Independent security assessment and remediation/retest of findings.

## Explicit prohibitions

Until the independent review, operational gates, approval-authority governance, and separate owner authorization are complete:

- Keep customer repositories and customer-source execution disabled.
- Do not connect the broker to Docker or build execution.
- Do not provision permanent service identities or install/start the example systemd unit.
- Do not begin Stage 2 VM implementation or customer pilot.
- Do not publish, release, or deploy artifacts.

Stage 1 implementation progress does not constitute Phase 6 acceptance or customer-pilot authorization.