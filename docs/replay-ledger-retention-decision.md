# Replay-ledger retention and recovery — decision proposal

**Status:** Owner-approved prototype behavior for read-only capacity handling; retention and recovery policy decisions remain open.
**Applies to:** Stage 1 synthetic-only broker state in `engine/customizer/runner_state.py` and `engine/customizer/local_runner_broker.py`.
**Reviewed code baseline:** `c699087bdaa8e312ba61ac4d1a645de0ef4c21d7`; current documentation baseline before this change: `350fa2b854064ab7e1d6355293dbf5bc672300a6`.
**Execution boundary:** The owner approved a narrow runtime change: status/result requests are read-only and do not consume durable request-ledger entries; cancel retains durable request-ID replay protection. No expiry, deletion, compaction, migration, key rotation, or trusted epoch is introduced.

## 1. Current implementation and observed limits

The SQLite state store keeps:
- job rows, including a unique approval ID;
- request IDs in `seen_requests`;
- one-time approval nonces in `seen_nonces`.

Signed protocol-v2 submission writes the job, request ID, and nonce in one transaction. Approval IDs are unique in the jobs table. The signed approval is currently limited to a maximum 30-minute validity window, with a 60-second future issue-time allowance. Request IDs are used for signed submissions and state-changing cancel operations. Status/result request IDs are transport correlation values only and are not persisted because these operations are read-only. Management requests do not carry their own timestamp or expiry.

The broker defines a maximum of 1,000 jobs and 10,000 request IDs. The request count is global across signed submissions and cancel operations. Status/result requests do not enter the durable ledger. At the request-ledger limit, new submissions and cancel operations are rejected, while authorized status/result inspection remains available. This preserves read-only operability without weakening durable replay protection for state-changing operations.

There is no automatic expiry, janitor, compaction, or supported reset procedure. Indefinite replay retention avoids silently reopening replay opportunities but eventually creates a capacity ceiling. Restoring an older SQLite backup can discard replay history written after that backup.

## 2. Security invariants

Any future policy or implementation must preserve all of the following:

1. An accepted approval, request, or nonce must not become acceptable again merely because a timer elapsed, a job row was deleted, or a database was restored.
2. An expired approval must be rejected independently of whether its nonce tombstone remains present.
3. Deleting job metadata must not delete the only evidence that its approval ID or nonce was consumed.
4. Restoring a backup must not roll replay protection back behind approvals accepted after that backup was taken.
5. If replay-state integrity or freshness cannot be established, submission must remain disabled and the broker must fail closed.
6. A capacity ceiling must not silently erase history or make recovery depend on an undocumented manual database edit.
7. Retention must not claim secure erasure. SQLite journals, filesystem snapshots, backups, and storage remanence require separate handling.

## 3. Keep separate lifecycles

Do not treat job rows and replay tombstones as one retention unit.

- **Job metadata:** May eventually be archived or deleted after a terminal state and an approved operational retention period. Current broker states are only queued/cancelled; do not infer a production lifecycle.
- **Approval-ID and nonce tombstones:** Must remain effective for the entire period in which the associated approval can be accepted. Since old keys/approvals do not currently have a governed retirement or epoch mechanism, the safe current rule is indefinite retention.
- **Signed-submit request IDs:** These are part of duplicate-submit protection. They may be redundant with approval-ID and nonce uniqueness for some replay cases, but do not remove one layer without tests proving the remaining invariants.
- **Cancel request IDs:** These protect a state-changing operation and remain durably recorded under the existing bounded request ledger. Duplicate cancel IDs are rejected. Capacity exhaustion still blocks new cancellations; no tombstones are evicted.
- **Status/result request IDs:** These are not persisted or deduplicated. Authorization and job lookup still occur on every request; repeated read-only inspection does not mutate state or consume ledger capacity.
- **Audit evidence:** If introduced later, it needs independent integrity, access, retention, and privacy rules; it is not automatically equivalent to the replay ledger.

A future schema should separate job metadata, approval tombstones, nonce tombstones, and any bounded management-request idempotency records. Any schema change requires a reviewed migration and backup/restore plan.

## 4. Recommended target design

**Recommendation: keep approval replay tombstones indefinitely until a governed trust-epoch mechanism exists; separately redesign management-request idempotency and capacity handling.**

A future implementation should be staged:

### Stage A — preserve current safety while improving operability
- Keep approval IDs and nonces durable and never auto-evict them.
- Retain the existing hard submission cap until a reviewed capacity design is implemented.
- Keep authorized status/result inspection available without writing request tombstones or bypassing peer authorization.
- Ensure capacity exhaustion clearly reports that submissions and new cancellations are disabled while operators can still inspect state and diagnose the condition.
- Do not permit cancel or other state-changing operations to bypass durable replay protections.

### Stage B — separate request classes
- Status/result are read-only and are excluded from persistent request-ID deduplication; each request still performs job lookup and peer authorization.
- Cancel remains a state-changing operation with durable request-ID replay protection. It is rejected when the shared durable request ledger is full.
- Keep signed submit replay protection independent of management-request counters.
- Give each ledger a separately documented limit, metric, error behavior, and recovery path.
- Ensure an exhausted management-request ledger cannot block safety-critical inspection or create an unbounded database write path.

### Stage C — only after approval governance exists
- Bind a trust epoch/key generation into the signed approval payload.
- Establish an independently protected, rollback-resistant current-epoch record.
- Define key activation, overlap, revocation, emergency disablement, and old-key retirement.
- Only after old approvals are provably invalid and restore freshness is established may old replay tombstones be considered for retirement.
- Treat compaction as storage maintenance, not as a security control or proof of secure deletion.

## 5. Backup and restore model

A normal SQLite backup represents its capture point; it cannot contain replay records committed later.

Before a restored broker may accept signed submissions, it must establish one of these conditions:

1. **Freshness reconciliation:** Compare the restored state with a separately protected, current high-watermark/epoch record that cannot be rolled back with the SQLite backup; or
2. **Trust invalidation:** Invalidate every approval that could have been accepted after the backup by moving to a new, owner-authorized trust epoch/key generation, and protect that new epoch against rollback.

The current implementation has no external high-watermark or trust-epoch store and cannot detect a valid stale backup. Therefore **do not resume signed submissions after a suspected or provenance-uncertain restore**; keep the broker stopped pending an explicitly controlled recovery. SQLite `quick_check` proves structural integrity, not freshness. The detailed proposal and current limitation are recorded in `docs/rollback-resistant-restore-design.md`.

A restore procedure must record backup identity/time, database integrity result, epoch/high-watermark comparison, operator, and the decision to resume. If the comparison cannot be made, remain offline.

## 6. Capacity and operational behavior

- Current hard limits are 1,000 jobs and 10,000 request IDs; these are prototype guardrails, not validated production capacity.
- At a replay-ledger limit, never evict old approval/nonce tombstones automatically.
- Distinguish submission capacity from operational read/diagnostic capacity.
- Expose bounded counters only: row counts, database size, configured limits, current epoch (if later implemented), and last verified backup/high-watermark. Never expose signatures, private keys, full approval payloads, or sensitive request contents.
- Alerting, backup rotation, archival, and recovery are separate controls and require tests.
- Do not claim physical erasure from deleting SQLite rows or files.

## 7. Required tests before implementation

- Replay rejected after broker restart and after backup/restore.
- Expired approval rejected even if its nonce is absent; consumed unexpired approval rejected while its tombstone remains.
- Job metadata archival/deletion does not remove approval or nonce replay protection.
- Clock skew at both allowed-window boundaries.
- Stale backup is detected and signed submissions remain disabled until freshness is re-established.
- Old-key/new-key overlap, revocation, emergency disablement, epoch rollback, and retirement (only after governance is approved).
- Capacity threshold rejects new signed submissions without deleting prior replay records.
- Capacity exhaustion does not prevent authorized read-only inspection or diagnostics.
- Management-request replay/idempotency behavior is tested separately for status, result, and cancel.
- Interrupted archival/compaction is atomic and recoverable, if eventually approved.

## 8. Owner decision recorded

The owner approved the narrow capacity-handling behavior implemented in this batch:

1. Status/result are read-only, remain available at request-ledger capacity, and do not persist request IDs. Peer authorization and job-existence checks still apply.
2. Signed submission retains durable request-ID, approval-ID, and nonce replay protection.
3. Cancel remains state-changing and retains durable request-ID replay protection; cancellation fails closed if the shared request ledger is full.
4. No replay tombstones are expired, deleted, compacted, or evicted.

The following decisions remain open and require separate design/approval, with qualified security review before production use: backup freshness/rollback protection; key/epoch governance; per-ledger limits and alert thresholds; and controlled recovery authority.

This proposal does not approve key rotation, a signing service, automatic expiry, database compaction, host provisioning, production operation, or customer-source execution. Those remain separate design and approval gates.
