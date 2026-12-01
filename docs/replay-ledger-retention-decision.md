# Replay-ledger retention and recovery — decision proposal

**Status:** Proposal for owner and independent-review discussion; not an approved operational policy.
**Applies to:** Stage 1 synthetic-only broker state in `engine/customizer/runner_state.py`.
**Execution boundary:** Documentation only. No expiry, deletion, compaction, migration, key rotation, or runtime behavior is introduced.

## 1. Current behavior

The SQLite state store keeps:
- job rows, including a unique approval ID;
- request IDs in `seen_requests`;
- one-time approval nonces in `seen_nonces`.

The broker writes job creation and replay records in one transaction. The database is private to the runner service identity, uses full synchronous commits, and is checked on startup. Replay records survive normal restart and online backup/restore. There is no automatic expiry, janitor, compaction, or supported reset procedure.

This indefinite retention avoids silently reopening replay opportunities, but it creates an unbounded-growth and eventual-capacity concern. A reset or restore from an older backup can also discard replay history unless the recovery procedure accounts for it.

## 2. Security invariants that any future policy must preserve

1. An approval, request, or nonce that has already been accepted must not become acceptable again merely because a timer elapsed, a job row was deleted, or a database was restored.
2. An expired approval must be rejected independently of whether its nonce tombstone remains present.
3. Deleting job metadata must not delete the only evidence that its approval ID or nonce was consumed.
4. Restoring a backup must not roll replay protection back behind approvals accepted after that backup was taken.
5. If replay-state integrity or freshness cannot be established, the broker must fail closed and require an explicitly controlled recovery.
6. Retention must not claim secure erasure. SQLite journals, filesystem snapshots, backups, and storage remanence require separate handling.

## 3. Records must have separate lifecycles

Do not treat the job row and replay tombstones as one retention unit.

- **Job metadata:** May eventually be eligible for archival or deletion after a terminal state and a separately approved operational retention period. The current prototype only supports queued/cancelled states, so no production lifecycle should be inferred.
- **Approval ID and nonce tombstones:** Must remain effective for at least the full period in which the corresponding approval could still be accepted, including maximum approval validity, permitted clock skew, and any replay window accepted by the verifier.
- **Request-ID tombstones:** Must remain effective for the complete request replay window. The exact relationship between request IDs, signed approval expiry, retries, and backup recovery must be specified before any pruning.
- **Audit evidence:** If introduced later, it needs its own integrity, access, retention, and privacy rules; it must not be assumed to be equivalent to the replay ledger.

A future schema may need dedicated tombstone tables so job metadata can be pruned without losing replay protection. That schema change requires a separately reviewed migration and backup/restore plan.

## 4. Options

| Option | Benefits | Risks / limitations |
|---|---|---|
| A. Keep replay records indefinitely | Simplest replay-safety model; no expiry race | Unbounded database growth; eventual capacity exhaustion |
| B. Time-based pruning | Bounded storage | Unsafe unless approval/request validity, clock skew, restore horizon, and replay windows are all bounded and enforced |
| C. Epoch/key-generation rotation | Allows retirement of old replay history after old approvals are no longer trusted | Requires governed key rotation, key IDs/epochs, revocation, trusted epoch persistence, and restore protection |
| D. External durable replay authority | Can centralize state across brokers | Adds service availability, authentication, cost, and operational dependencies; outside current free/local prototype |

## 5. Recommended direction for a future design

Do not add time-based deletion as a standalone change.

For a future production-capable design, prefer a governed key/epoch lifecycle combined with bounded approval validity and durable replay tombstones. A pruning rule may be considered only when all of the following are defined and tested:

- maximum signed-approval lifetime and allowed clock skew;
- exact request-ID and nonce replay semantics;
- key identifier and epoch binding in the signed payload;
- key activation, overlap, revocation, emergency disablement, and old-key retirement;
- a trusted monotonic or otherwise rollback-resistant record of the active epoch;
- maximum backup age and a restore procedure that cannot roll back replay state;
- explicit behavior when the replay ledger reaches a configured capacity threshold;
- auditability of pruning, key retirement, backup expiry, and recovery.

Until these prerequisites exist, retain replay records and reject new work safely if a hard capacity limit is reached. Do not silently prune, reset, or restore an older replay ledger to recover capacity.

## 6. Backup and restore requirements

A future operational design must address the stale-backup problem explicitly. A normal SQLite backup preserves the state at its capture point; it cannot contain replay records written later.

Before a broker can resume accepting submissions after restore, it must establish one of the following:
- replay state is reconciled with a separately protected, current high-watermark/epoch record; or
- all approvals that could have been accepted after the restored backup are invalidated through a controlled key/epoch change, and the new trust state is protected against rollback.

If neither can be established, remain offline/fail closed. Do not assume that a successful SQLite integrity check proves replay-state freshness.

## 7. Capacity and operational behavior

- Define hard limits for database size and each ledger before production use.
- At a limit, reject new submissions/requests with an explicit capacity error; never evict old replay IDs automatically.
- Expose only bounded operational counters, not approval payloads, signatures, private keys, or sensitive request contents.
- Alerting, backup rotation, archival, and recovery must be tested as separate controls.
- Do not claim physical erasure from deleting SQLite rows or files.

## 8. Required tests before implementing retention

- Rejected replay after broker restart and after backup/restore.
- Expired approval rejected even if its nonce is absent (and a consumed unexpired approval rejected while its tombstone remains).
- Job metadata deletion/archival does not remove approval or nonce replay protection.
- Clock skew at both boundaries of the allowed window.
- Restore of an older backup is detected and blocks service until replay freshness is re-established.
- Key rotation with old/new key overlap, revocation, emergency disablement, and retirement.
- Capacity threshold fails closed without deleting prior replay records.
- Interrupted pruning/archival is atomic and recoverable, if pruning is eventually approved.

## 9. Decision required before implementation

The owner and independent reviewer must agree on:
1. the replay validity and retention windows;
2. the backup freshness and rollback-protection model;
3. the key/epoch governance model;
4. capacity thresholds and fail-closed behavior;
5. whether the prototype remains indefinite-retention or moves to a governed lifecycle.

This proposal is not a decision to implement key rotation, a signing service, automatic expiry, database compaction, or production operation. Those remain separate design and approval gates.
