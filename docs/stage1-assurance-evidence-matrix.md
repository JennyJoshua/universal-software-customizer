# Stage 1 assurance evidence matrix and exit gates

**Status:** Planning and evidence-tracking aid; not a security certification or production-readiness declaration.
**Scope:** Current Stage 1 local-runner prototype and its synthetic-only broker boundary.
**Last reconciled baseline:** Main commit `350fa2b854064ab7e1d6355293dbf5bc672300a6` (2 December 2026).
**Execution boundary:** Documentation only. This file does not enable customer-source handling, job execution through the broker, host provisioning, production deployment, or a customer pilot.

## 1. Purpose

This matrix separates what has been implemented and tested from what remains an unverified assumption or release gate. A passing CI run establishes only that the tests in that run passed. It does not establish host security, physical failure resilience, independent assurance, or production readiness.

Evidence must identify the exact commit, environment, test method, result, limitations, and reviewer. Do not mark a gate complete from documentation alone.

## 2. Evidence status definitions

- **Implemented / CI-tested:** A corresponding implementation and automated test exist in the repository; record the exact workflow run and commit.
- **Synthetic or mocked only:** Evidence uses synthetic inputs, mocks, or simulated failures; it does not prove behavior against a real host/service failure.
- **Documented only:** A design or procedure exists, but has not been operationally validated.
- **Not yet tested:** No adequate evidence is currently recorded.
- **Blocked / decision required:** Progress depends on an owner decision, external capability, or approval gate.

## 3. Assurance matrix

| Area | Current evidence | Remaining evidence / acceptance gate | Status |
|---|---|---|---|
| Protocol bounds and parsing | Bounded protocol and deterministic malformed-input/fuzz mutation tests | Preserve exact CI run and commit evidence; add regression cases for any discovered parser issue | Implemented / CI-tested |
| Broker identity boundary | Synthetic Unix-socket broker/client; SO_PEERCRED requester UID checks | Validate service accounts and socket permissions on a dedicated supported host; test unauthorized local identities | Synthetic / host validation open |
| Durable broker state | SQLite persistence, replay checks, restart recovery and corruption handling tests | Exercise real host interruption and storage error modes; document supported filesystem and backup assumptions | Implemented / simulated failures |
| Approval signature verification | Ed25519 protocol-v2 verification, configured key fingerprint, expiry and signed-field mutation tests | Human identity, delegated authority, custody, rotation, revocation and emergency-disablement are not implemented | Synthetic only / governance open |
| Replay protection | Durable request/nonce ledger, atomic transaction tests and bounded capacity rejection; PR #118 keeps authorized status/result inspection available at capacity while submit/cancel retain durable replay checks | Rollback-resistant freshness across backup/restore; independent witness or governed epoch; safe capacity lifecycle | Read-only capacity behavior implemented / CI-tested; restore freshness design proposal only |
| Backup and restore | Online backup/restore test proves preservation of replay records present at backup time; SQLite integrity/schema/permissions checks | Detect a valid but stale backup using an independently protected witness or governed trust epoch; fail-closed quarantine; recovery reconciliation tests | Existing backup test is not stale-backup detection; design proposal in `docs/rollback-resistant-restore-design.md`; implementation and operational validation open |
| Docker runner isolation | Earlier live trusted-main runs against selected synthetic fixtures; cleanup error paths additionally mocked | Re-run on supported disposable host; adversarial boundary tests and independent review; do not infer container escape resistance | Limited evidence |
| Cleanup and resource lifecycle | Mocked volume/container cleanup success and failure scenarios | Real daemon interruption, residual resource detection, host reboot and repeated cleanup validation | Mocked / live validation open |
| Resource limits and bounded load | Sequential synthetic broker status requests and capacity rejection test | Long-duration and concurrency stress on target host; measure CPU, memory, disk growth, queue behavior and recovery | Bounded synthetic only |
| Service installation and host hardening | Foreground service CLI, graceful signals, example systemd unit and provisioning runbook | Dedicated host provisioning, account/permission verification, service restart, logs, monitoring and rollback drill | Documentation only |
| Physical/storage failure | Simulated transaction rollback and SQLite page exhaustion | Controlled tests for abrupt power loss, filesystem/storage errors and full-disk behavior on disposable hardware/VM with recovery evidence | Not yet tested |
| Approval governance | Role/key lifecycle decision proposal | Owner and independent reviewer must approve authority model before any permanent key or signing service | Proposal only |
| Internal source-level review | Internal review recorded in `docs/internal-security-review.md` (baseline `c699087bdaa8e312ba61ac4d1a645de0ef4c21d7`); workflow dependency gap fixed in PR #115 / CI #399 | This review is not independent assurance; qualified external review of threat model, code, host boundary, key custody, restore and test evidence remains open | Internal review completed / independent review not completed |
| Stage 2 disposable VM | Architecture direction documented | Design review, isolated VM lifecycle, authenticated guest channel, teardown, limits, failure tests and security review | Not implemented |
| Customer-source workflow | Explicitly excluded from broker; synthetic metadata only | Separate threat model, consent, source handling, secrets, isolation, artifact controls and approval gates before any future consideration | Disabled / out of scope |
| Production and customer pilot | No production runner or pilot accepted | Formal owner acceptance after all applicable gates, independent review, documented operations and explicit authorization | Not authorized |

## 4. Required evidence packet for each validation activity

Every test or review record should include:

1. **Identity:** activity name, issue/PR, exact Git commit SHA, workflow run or test artifact.
2. **Environment:** OS/kernel, host or VM type, filesystem, runtime versions, relevant configuration, and whether the environment is disposable.
3. **Method:** exact test objective, setup, steps, input class, fault injection method, and expected result.
4. **Observed result:** pass/fail, logs, metrics, residual resources, recovery outcome, and deviations.
5. **Limitations:** mocks, synthetic fixtures, skipped cases, unavailable hardware, or assumptions.
6. **Review:** who executed it, who independently reviewed the evidence, findings, and remediation references.

Do not include secrets, private keys, customer data, or sensitive host credentials in evidence artifacts.

## 5. Recommended validation sequence

The following order reduces the risk of testing later layers on an unverified foundation:

1. **Close design decisions:** replay-ledger retention/restore and approval-authority governance. Record owner decisions; proposals are not approvals.
2. **Independent design review:** ask an appropriately qualified reviewer to assess the current synthetic-only architecture and identify prerequisites before host testing. Do not represent CI as independent review.
3. **Dedicated disposable-host setup:** use a non-production, disposable environment. Verify service identity, socket permissions, filesystem, resource ceilings, monitoring and rollback.
4. **Host-level functional tests:** verify broker startup/restart, requester identity rejection, persistence, replay behavior, backup/restore, cleanup and resource limits.
5. **Controlled failure tests:** simulate process termination, host restart, full disk, filesystem errors and storage interruption. Physical power-loss testing requires an explicitly approved disposable setup and recovery plan.
6. **Long-duration stress:** measure bounded resource use, ledger growth, latency, cleanup and recovery under sustained and concurrent synthetic load.
7. **Stage 2 design and implementation:** only after the Stage 1 host boundary is sufficiently evidenced; preserve the broker/guest separation and per-job authentication.
8. **Independent re-review:** verify remediations and reassess the complete boundary before any proposal to handle customer sources.
9. **Separate pilot decision:** only after evidence review and explicit owner approval. A pilot is not implied by completing engineering tasks.

## 6. Exit gates

Stage 1 must not be described as accepted or production-ready until all applicable gates below have objective evidence and owner sign-off:

- [ ] Protocol, identity, authorization, persistence and replay invariants have tests tied to an immutable commit.
- [ ] Retention, backup freshness, restore and capacity lifecycle decisions are approved and implemented safely.
- [ ] Approval authority, human identity, key custody, rotation, revocation and emergency disablement are approved and validated before real approvals are claimed.
- [ ] Dedicated-host setup and service isolation have been independently checked.
- [ ] Host restart, storage failure, full-disk and recovery behavior have been tested in a disposable environment.
- [ ] Cleanup and resource limits have live-daemon evidence, not only mocked tests.
- [ ] Long-duration and concurrency stress have bounded, reviewed results.
- [ ] Independent security review findings are documented, prioritized and closed or explicitly risk-accepted by the owner.
- [ ] Operational monitoring, incident response, backup/restore and rollback procedures are validated.
- [ ] Stage 2 is separately reviewed before any guest execution or customer-source capability is enabled.
- [ ] The owner explicitly accepts the resulting scope and authorizes any pilot as a separate decision.

## 7. Current release posture

The current repository state is a Stage 1 prototype with meaningful synthetic and automated evidence. It is not an independently assessed secure runner, not a production execution service, and not approved for customer-source processing or customer pilots.

Continue with small, evidence-producing batches. Prefer documentation, test coverage and synthetic-only validation until the host, governance and independent-review gates are ready. Any step involving paid infrastructure, production deployment, permanent signing keys, customer data/source code, or a pilot requires a separate explicit decision.
