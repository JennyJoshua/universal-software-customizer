# USC — Independent Security Review Brief

**Status:** Review preparation only; this is not an independent security assessment.
**Prepared:** 1 December 2026
**Code review target:** JennyJoshua/universal-software-customizer, main revision bcc7a2f9e8f477cc25106c6ff0101216a69d303e (1 December 2026).
**Scope note:** The review target is the code revision above. This documentation-only reconciliation is separate and does not change that code target.
**Execution boundary:** Synthetic fixtures only. Customer repositories and customer-source execution remain disabled.

## 1. Purpose and required independence

This brief defines a bounded independent review of the Phase 6 isolated-build controls and Stage 1 runner broker. The reviewer must independently inspect the exact target revision, source, workflows, tests and evidence. A review by the project implementer or an AI assistant is not an independent security assessment or penetration test.

The reviewer must disclose identity, qualifications, conflicts of interest, methodology, tools, environment, limitations and exact revision assessed.

## 2. Review objectives

1. Assess the Docker runner threat model and trust placed in the host, kernel, Docker daemon and administrators.
2. Assess separation between control-plane UID, runner UID, broker-owned state and the independent approval authority.
3. Assess Unix socket permissions, SO_PEERCRED checks, operation/job authorization, protocol validation, downgrade/replay resistance and malformed/slow client handling.
4. Verify Ed25519 signature validation, trusted-key fingerprint checks, canonical payload binding, expiry and requester UID binding.
5. Verify atomic job/request/approval/nonce writes, restart/crash behavior, corruption handling, capacity failure, backup/restore and cleanup.
6. Assess key custody, filesystem permissions, systemd hardening, retention/deletion and operational recovery.
7. Assess GitHub Actions permissions/triggers, immutable action pins, hash-locked dependencies and trusted-main restrictions.
8. Identify vulnerabilities and operational/design gaps that must be remediated before any customer-source pilot.

## 3. Components and evidence to inspect

### Stage 1 broker and protocol
- engine/customizer/local_runner_broker.py — socket broker, SO_PEERCRED, dispatch, signature verification and atomic acceptance.
- engine/customizer/runner_protocol.py — protocol-v1 status/cancel/result validation and peer authorization.
- engine/customizer/runner_approval.py — protocol-v2 envelope, canonical payload, trusted-key checks and OpenSSL Ed25519 verification.
- engine/customizer/runner_state.py — SQLite schema, ownership/permissions, transactions and replay ledgers.
- deploy/systemd/usc-runner-broker.service.example and deploy/systemd/broker.env.example.
- docs/runner-broker-host-provisioning.md, docs/approval-signature-contract.md, docs/stage1-local-runner-prototype.md.

### Existing isolated build and provenance
- engine/customizer/build_runner.py, build_approval.py, build_evidence.py.
- engine/customizer/source_snapshot.py and source-review/secret-scanning modules.
- engine/customizer/provenance.py and associated schemas.
- docs/isolated-build-model.md, docs/retention-and-deletion-policy.md, docs/security-model.md.

Trace every supported CLI/API path to the low-level runner. Confirm the receipt-consuming approval entry point is the only supported execution path and that the internal low-level function cannot be reached through a public interface. Python underscore privacy is not a security boundary against malicious same-user code.

### Tests and workflows
- tests/test_local_runner_broker.py
- tests/test_runner_protocol.py and tests/test_runner_protocol_fuzz.py
- tests/test_runner_approval.py and tests/test_runner_approval_verifier.py
- tests/test_runner_state.py
- tests/integration/test_runner_service_identity.py
- .github/workflows/ci.yml
- .github/workflows/python-container-smoke.yml
- .github/workflows/usc-cleanup-verification-ref.yml
- .github/workflows/live-sync-acceptance.yml (if present at target revision)

Verify current permissions, triggers, immutable action commit pins, hash-locked dependency installation, secret availability, and privileged-resource access from actual workflow files.

### Implementation evidence already recorded
- PR #99; CI #364/#367: fixed-path OpenSSL Ed25519 verifier and synthetic key/identity tests.
- PR #100; CI #369: durable unique nonce replay ledger and schema-v2 fail-closed behavior.
- PR #101; CI #371/#373: signed protocol-v2 submission required; unsigned v1 submit rejected; SO_PEERCRED requester UID binding; atomic job/request/approval/nonce writes.
- PR #102; CI #375: deterministic bounded protocol fuzz/mutation tests; not exhaustive fuzzing.
- PR #103; CI #377: uncommitted-transaction process-death rollback, simulated SQLite page exhaustion and online backup/restore; not physical power-loss or storage-hardware validation.
- PR #105; CI #379: documentation reconciliation.
- PR #106; CI #381: Ed25519 mutation tests for all mutable signed fields and unsupported policy-version changes.
- PR #107: independent-review preparation brief.
- PR #108; CI #386: reconciled Stage 1 implementation and remaining-gate documentation.
- PR #109; CI #387: added mocked-Docker failure tests for output-volume and exact-run labelled-container cleanup; no live daemon failure was induced.
- PR #110; CI #389: added bounded synthetic broker stress coverage (120 sequential status requests) and request-capacity rejection checks; not a long-duration host stress test.
- PR #81: immutable full-SHA GitHub Actions pins and checkout credential persistence disabled.
- PR #82; CI #300: SHA-256 hash-locked Python dependency installation, pip check and 307-test run.
- Earlier live Docker trusted-main runs #5/#6: selected real-Docker isolation/export/cleanup smoke tests on synthetic fixtures only. These are not container-escape tests.

The reviewer must independently open relevant CI runs and logs. This table is an index, not a substitute for reproducing or inspecting evidence.

## 4. Explicit trust assumptions and residual risks

The current design trusts host root/kernel/administrators; Docker daemon and its administrator for the existing Docker runner; OpenSSL binary and package chain; approval-authority identity and private-key custody; trusted public-key provisioning; broker executable and runner-owned state; GitHub Actions/trusted-main CI; and any future VM/hypervisor/provider infrastructure.

Known open limitations:
1. **Human consent/governance:** a valid signature proves the configured key signed a payload, not that a human reviewed or approved it. Authentication, governance, key rotation/revocation and emergency disablement are not implemented.
2. **No production key lifecycle:** CI uses synthetic ephemeral keys and identities; no permanent approval authority or signing service exists.
3. **Metadata-only broker:** it creates synthetic queued metadata only. It does not fetch/upload source, invoke Docker, execute builds, export artifacts, or release/deploy.
4. **No disposable VM stage:** the architecture prefers a disposable VM per job, but Stage 2 is not implemented or approved.
5. **No dedicated-host validation:** systemd/provisioning instructions are examples; no permanent accounts or units have been installed by the project.
6. **Storage assurance is bounded:** actual power-loss, storage-device failure and fsync-error injection remain untested.
7. **Retention/operations:** the approval/request/nonce replay ledgers have no automatic expiry or janitor; records persist across broker restarts and backups, and there is no defined safe compaction/reset lifecycle. Existing state tests cover replay persistence across restart and backup/restore. PR #109 adds fail-closed cleanup-failure tests for the Docker runner using mocked daemon responses, not real daemon-failure validation. PR #110 adds bounded broker request stress, not long-duration host stress. Physical secure erasure cannot be claimed.
8. **Docker runner residuals:** daemon trust, same-OS-user tampering, finite secret scanning and unsigned provenance remain material Phase 6 boundaries.
9. **No independent assessment:** this brief is preparation, not a review result.

## 5. Minimum review scenarios

- Spoofed/unauthorized peer UID; control-plane attempts to read runner state or private approval keys.
- Duplicate request/approval ID or nonce; expired request; wrong key/fingerprint/signer; altered source/profile/image/policy/requester fields; protocol-v1 downgrade.
- Duplicate JSON keys, malformed UTF-8, oversized payload, deep nesting, unexpected types, slow/partial clients and connection exhaustion.
- Broker restart, abrupt process termination during transaction, database corruption/full conditions, backup/restore, permissions drift, stale sockets and interrupted shutdown.
- Public-key symlink/hard-link/FIFO/writable/oversized path attacks; temporary-file permissions and cleanup.
- systemd sandbox compatibility, UID/GID ownership, runtime/state directory modes, journal leakage, restart behavior and least privilege.
- Docker mount/network/resource boundaries, output races, cleanup failures and workflow permissions.
- Supply-chain assumptions for OpenSSL, Python dependencies, GitHub Actions, build/export images and image provisioning.

Do not perform destructive or production-host testing without a separately approved test environment and explicit scope.

## 6. Required reviewer report

Return a written report containing:
- Reviewer identity/qualifications, date, exact revision, scope and conflicts.
- Methodology, tools, environments, tests performed and not performed.
- Findings with severity, affected file/line/workflow, preconditions, impact, reproducible evidence and remediation.
- Clear separation of exploitable vulnerabilities, design weaknesses, operational gaps and accepted residual risks.
- A verdict on whether the synthetic Stage 1 broker is safe to continue testing.
- A separate verdict on customer-source pilot readiness; a Stage 1 pass must not imply pilot approval.
- Retest evidence for each remediated finding.

## 7. Project gates and prohibitions

This brief does not authorize permanent host provisioning, account creation, systemd installation/start, Stage 2 VM implementation, customer repositories, customer-source execution, public API exposure, production deployment, artifact release or paid services.

Continue synthetic-fixture-only testing. Before any customer-source pilot, require an independent security review, written threat model, authenticated human-consent/approval authority, validated isolated host/VM infrastructure, completion of applicable operational gates, and separate explicit owner approval.