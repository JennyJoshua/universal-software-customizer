# USC — Internal security review and remediation record

**Review type:** Internal implementation review by ChatGPT; not an independent security assessment, penetration test, or certification.
**Reviewed repository:** `JennyJoshua/universal-software-customizer`
**Source baseline:** `c699087bdaa8e312ba61ac4d1a645de0ef4c21d7` (code and workflow review baseline, 2 December 2026)
**Remediation:** PR #115 merged as `b3e691bc6ee260a56b1f794ee10ce6140b16b4b7`; CI run #399 passed.
**Scope:** Stage 1 local runner broker, protocol-v1/v2 validation, Ed25519 approval verification, SQLite state handling, systemd example, CI and live-validation workflows, and Phase 6 trust-boundary documentation.
**Execution boundary:** Source inspection only in this review. Existing automated evidence is described with its recorded limitations. No host, Docker daemon, production environment, customer repository, or customer source was accessed.

## Executive conclusion

The inspected Stage 1 broker has meaningful fail-closed controls for its stated synthetic-metadata purpose: bounded messages, strict schemas, kernel peer-UID checks, fixed-path Ed25519 verification, durable replay checks, transactionally recorded synthetic jobs, and private broker-owned state. Its implementation does not connect broker submissions to Docker or build execution.

I did not establish a directly exploitable remote or privilege-escalation vulnerability in the reviewed Stage 1 paths through source inspection alone. This is not a clean bill of health: source inspection cannot prove runtime behavior, host isolation, resistance to a malicious host administrator, or absence of defects elsewhere in the repository.

**Decision:** Continue synthetic-only development and CI validation. Do not enable customer-source execution, install the example service, implement Stage 2 execution, or authorize a customer pilot on the strength of this internal review.

## Findings

### F-01 — Live validation workflows bypassed the repository's hash-locked dependency process
**Severity:** Medium (supply-chain and reproducibility weakness)
**Affected files:** `.github/workflows/docker-live-validation.yml`, `.github/workflows/usc-live-sync-accept.yml`
**Evidence:** Both workflows installed the latest pip and then installed the project with `pip install -e ".[dev]"`. In contrast, the main CI workflow installs `constraints.lock` with `--require-hashes` and installs the project with dependency resolution disabled. The two validation workflows therefore had a weaker and time-varying dependency installation path.
**Impact:** A changed upstream package or package-index compromise could alter the code exercised by live validation without a corresponding reviewed lockfile change. It also makes historical results less reproducible.
**Remediation:** Use the same hash-locked dependency installation and no-dependency editable project install as CI. **Remediated:** PR #115 merged as `b3e691bc6ee260a56b1f794ee10ce6140b16b4b7`; CI run #399 passed.

### F-02 — Broker availability is bounded per connection but not resistant to an authorized local client exhausting service time
**Severity:** Low (availability / operational residual)
**Affected file:** `engine/customizer/local_runner_broker.py`
**Evidence:** The broker serves one accepted Unix-socket connection at a time. A client can occupy that request slot until the two-second connection timeout, and the listen backlog is finite.
**Impact:** A process with socket access can delay other local clients by opening slow or partial requests. The socket group is intended to contain trusted local service identities, and the broker is not network exposed; this is primarily a local availability concern, not a remote attack path.
**Recommendation:** Before any broader local-client exposure, consider a bounded worker model or explicit rate/concurrency controls with tests. Do not increase complexity merely to claim general DoS resistance.

### F-03 — Replay ledgers have no safe automatic retention or compaction lifecycle
**Severity:** Medium (availability / recoverability; previously tracked)
**Affected files:** `engine/customizer/runner_state.py`, `docs/stage1-assurance-evidence-matrix.md`
**Evidence:** Request and nonce replay records persist in SQLite. Capacity limits eventually reject new state-changing work, and no expiry/compaction mechanism is implemented. PR #118 preserves authorized read-only status/result inspection at capacity. Backup restore can reintroduce older replay state: startup checks schema, permissions and SQLite `quick_check`, but has no independent freshness anchor and cannot distinguish a valid stale backup.
**Impact:** A long-lived service can reach a fail-closed capacity ceiling; an unsafe restore/reset policy could weaken replay guarantees.
**Recommendation:** Keep replay tombstones durable and do not implement cleanup/reset. The rollback-resistant restore design is recorded in `docs/rollback-resistant-restore-design.md`; it recommends an independently administered monotonic witness and fail-closed quarantine, but is a proposal only. Until implemented, do not resume signed submissions after a suspected or provenance-uncertain restore.

### F-05 — Request-ledger exhaustion also blocks status, cancel, and result operations
**Severity:** Medium (availability / operability)
**Affected file:** `engine/customizer/local_runner_broker.py`
**Evidence:** The broker checks the global `MAX_REQUESTS` count before every status, cancel, and result operation. Request IDs for signed submissions and all management operations share `seen_requests`. When the 10,000-row limit is reached, subsequent management operations are rejected with the capacity error, including read-only status/result requests.
**Impact:** Capacity exhaustion can leave an operator unable to inspect or cancel existing synthetic jobs through the broker, even though the intended safety response is to stop accepting new work.
**Recommendation:** Keep signed-submit replay protection fail-closed, but design separate request classes and preserve a bounded, authorized read-only diagnostic path. Define cancel idempotency separately. Do not simply remove request-ID checks or prune rows until replay semantics and regression tests are approved.

### F-04 — The legacy local build receipt is not an independent approval authority
**Severity:** High if misrepresented; known architectural boundary
**Affected files:** `engine/customizer/build_approval.py`, `engine/customizer/build_runner.py`
**Evidence:** The legacy local receipt uses a local HMAC state key and is bound to the local runner state. This can protect against accidental modification within the intended workflow, but a same-OS-user attacker who can alter the local state/key or execute arbitrary Python as that user is outside the protection boundary. The low-level runner must remain an internal implementation path.
**Impact:** It must not be described as human identity, independent consent, or protection from a malicious same-user actor. The Stage 1 Ed25519 broker contract is a separate synthetic metadata mechanism and does not itself establish human governance.
**Recommendation:** Preserve the documented trust assumption. Do not expose low-level execution or treat local HMAC as independent approval.

## Controls confirmed by source inspection

- Broker rejects root execution and obtains peer identity from kernel `SO_PEERCRED`.
- Protocol-v1 submit is rejected; protocol-v2 has strict schema validation, duplicate-key rejection, UTC timestamps, bounded expiry, digest pins, canonical payload construction and a 64-byte Ed25519 signature.
- The broker compares signed requester UID to the kernel peer UID and checks the configured submitter/operator allowlist.
- Request ID and nonce replay writes, and the job row containing the unique approval ID, are performed in one SQLite transaction.
- The broker stores synthetic queued metadata only. No Docker invocation, source retrieval, build execution, artifact export, release or deployment is wired into broker submission.
- SQLite state is required for signed submissions; database and state-directory ownership/modes are checked, and the database uses full synchronous mode.
- Main CI uses immutable action commit pins, read-only repository permissions, disabled checkout credential persistence, and hash-locked dependencies.
- The systemd unit is an example with no-new-privileges, private temporary/network/device namespaces, restrictive filesystem settings and no capabilities. It has not been installed or validated on a dedicated host.

## Evidence limitations and open gates

The following remain unproven or incomplete:
1. No independent security assessment or penetration test has occurred.
2. No dedicated-host/systemd installation or host identity validation has occurred.
3. No physical power-loss, storage-device failure, or fsync-error injection has occurred.
4. Docker cleanup failure evidence is mocked; earlier live Docker checks cover selected synthetic fixtures only and are not container-escape tests.
5. The 120-request broker stress check is sequential and synthetic, not long-duration or concurrent host stress.
6. Approval-authority governance, human authentication/consent, permanent key custody, rotation, revocation and emergency disablement are not implemented.
7. Retention, backup freshness and rollback-resistant restore remain unresolved. PR #118 resolved the read-only status/result availability portion of F-05; new submissions and cancellations still fail closed at the shared request-ledger capacity.
8. Stage 2 disposable VM execution is not implemented.
9. Customer-source processing, customer pilots, production deployment, release and publishing remain unauthorized.

## Remediation and next sequence

- [x] Bring the two live-validation workflows onto the hash-locked dependency process (PR #115; CI #399 passed; merged).
- [ ] Preserve the synthetic-only boundary while extending test coverage for any future findings.
- [ ] Obtain owner decisions on retention and approval-authority governance before implementing either policy.
- [ ] Validate service identity, filesystem permissions, restart, recovery, cleanup and monitoring on a separately approved disposable host.
- [ ] Complete controlled storage-failure and long-duration/concurrency testing in an approved disposable environment.
- [ ] Complete a qualified independent security assessment before any customer-source pilot is considered.
- [ ] Require separate explicit owner authorization for any pilot, production deployment, permanent key, paid service or customer-source handling.

## Review limitation

This report records an internal source-level review and remediation action. It does not substitute for independent review, runtime testing, a threat-model sign-off, or owner acceptance. No customer-source or production authorization is granted.
