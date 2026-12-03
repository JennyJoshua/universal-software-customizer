# Rollback-resistant replay-state restore — design decision record

**Status:** Design proposal only. No restore authorization, runtime change, migration, external service, key rotation, or production policy is approved by this document.
**Scope:** Stage 1 synthetic-only broker state in `engine/customizer/runner_state.py`.
**Current main baseline reviewed:** `93abf325f49a7f4f7020a99d392d3387561007b3`.

## 1. Executive finding

The current SQLite store checks file ownership and permissions, schema version, and `PRAGMA quick_check`. Those controls detect several unsafe-file and structural-corruption conditions. They do **not** prove that the database contains the newest committed replay history.

The existing backup/restore test proves that a clean online backup preserves the job, request-ID, approval-ID, and nonce records present at the time of backup. It does not test a stale backup taken before later approvals were consumed. The current startup path has no independent freshness anchor and therefore cannot distinguish an original database from an older, structurally valid copy restored over it.

**Important current limitation:** if an older but valid SQLite backup is placed at the active state path, the current implementation may start from it and accept a previously consumed approval again if that approval's replay evidence is absent from the restored copy. This is a source-level limitation, not a demonstrated production incident. Do not interpret `quick_check=ok` or a successful backup restore as proof of freshness.

## 2. Non-negotiable invariants

1. No approval ID, nonce, or signed-submit request ID that was previously accepted may become acceptable again because a database was restored, copied, rolled back, or replaced.
2. SQLite integrity and freshness are separate properties. A structurally valid database can still be stale.
3. If the active database cannot be reconciled with an independently protected freshness authority, signed submissions remain disabled.
4. A freshness authority must not be restored from the same backup set or rollback domain as the SQLite database it protects.
5. A local marker, timestamp, sequence number, hash, or second SQLite file on the same host is not, by itself, a rollback-resistant anchor. It may be copied or rolled back together with the database.
6. Do not delete, expire, compact, or evict replay tombstones as a substitute for proving freshness.
7. A recovery operation must be auditable, explicitly authorized, and testable. No silent fallback to a new empty database is permitted.

## 3. Design options

### Option A — independent monotonic witness (recommended target)

Before enabling an initially empty witness against an existing broker database, the legacy replay-ledger inventory must be enrolled using [docs/monotonic-witness-bootstrap-design.md](monotonic-witness-bootstrap-design.md). The current schema has separate approval-ID, nonce, and request-ID sets and cannot reconstruct historical full signed claim records. No activation is safe until all legacy identifiers are imported and reconciled exactly.


The protocol and crash-consistency contract is specified separately in [`docs/monotonic-witness-protocol-contract.md`](monotonic-witness-protocol-contract.md). It defines an immutable claim operation, uniqueness rules, authenticated checkpoints, broker submission ordering, and failure handling. The witness claim is an irreversible consumption reservation; it is not, by itself, a user-visible successful job acceptance. The broker may report acceptance only after both the witness claim and local SQLite transaction are durable. The contract requires deterministic, domain-separated `job_id` and `claim_id` derivation so a broker restart does not depend on a process-memory-only pending identity. Because the current protocol-v2 `request_id` is outside the signed payload, exact retries must reuse it; otherwise the broker must reconcile by signed approval identity and payload digest, or fail closed without creating another job.

Introduce a separately administered witness service or control-plane store that maintains an append-only, monotonic record of accepted approval consumption. It must be protected by an independent access boundary and a rollback-resistant storage/administration model.

For each accepted signed submission, the witness records enough information to identify the consumed approval and bind it to the exact signed request, for example:
- trust epoch / key generation;
- monotonically increasing sequence or witness transaction ID;
- approval ID and nonce;
- signed-submit request ID;
- canonical approval-payload digest;
- broker identity and acceptance time.

The broker must not report a submission as accepted until both the witness record and local SQLite transaction are durable. A failure or ambiguous outcome at either side disables further submissions until reconciliation. The protocol must explicitly handle crashes between witness recording and local commit; a witness record without its matching local record is a safe availability failure, not a reason to discard the witness entry.

On startup or restore:
1. authenticate to the witness using a credential not stored in the SQLite backup;
2. obtain an authenticated current checkpoint / high-watermark and the witness's accepted-record set or a verifiable inclusion/reconciliation proof;
3. run SQLite structural and schema checks;
4. prove that the local database contains every witness-confirmed accepted submission through the checkpoint and that its epoch matches;
5. if any record is missing, the checkpoint is unavailable, proof validation fails, or the result is ambiguous, keep signed submission disabled;
6. resume only after an explicit, auditable reconciliation decision.

A high-watermark number alone is insufficient if the local database cannot prove which approvals/nonces correspond to all positions below that watermark. The witness design must provide verifiable record reconciliation, not merely compare timestamps or counters.

**Trade-off:** this adds an external availability dependency and operational complexity. A witness outage must fail closed for new submissions. The design is stronger only if the witness's identity, storage, backups, administration, and credentials are genuinely independent of the broker database rollback domain.

### Option B — governed trust-epoch invalidation

A recovery authority can invalidate all approvals issued under the potentially rolled-back trust epoch, establish a new epoch, and provision a new signing key. The current epoch and key authority must themselves be protected outside the SQLite rollback domain.

This can make missing old replay tombstones irrelevant only if:
- every approval cryptographically binds its epoch/key generation;
- old epochs and keys are rejected after recovery;
- no old-key overlap remains that could accept pre-restore approvals;
- key custody, owner identity, activation, revocation, emergency disablement, and audit are governed;
- the current epoch cannot be rolled back with the database.

The current protocol and governance do not provide this complete mechanism. This option requires a separate owner decision and security review; it is not a quick reset or permission to delete replay history.

### Option C — local sidecar / timestamp / hash file

A separate file, local counter, SQLite table, filesystem timestamp, or checksum on the same host is **not accepted as the sole freshness authority**. A stale backup or snapshot may restore both the database and its sidecar. A checksum detects accidental changes only when its trusted reference is stored independently.

This option may help detect accidental corruption, but it does not solve hostile or accidental rollback.

## 4. Recommended recovery state machine

The future broker should make restore state explicit rather than infer freshness from successful SQLite startup.

| State | Meaning | Signed submissions |
|---|---|---|
| `UNVERIFIED` | Startup, restore, witness outage, or unknown provenance | Disabled |
| `VERIFYING` | SQLite integrity plus independent witness reconciliation in progress | Disabled |
| `FRESH` | Database and witness agree for the current trust epoch/checkpoint | Allowed subject to all existing approval checks |
| `QUARANTINED` | Missing records, epoch mismatch, failed proof, rollback suspicion, or ambiguous transaction | Disabled |
| `RECOVERY_PENDING` | Explicit owner-authorized recovery/invalidation procedure underway | Disabled |

Read-only diagnostics may be exposed only through the existing authenticated peer checks and must not imply that the database is fresh. No broker API should permit an ordinary operator request to clear quarantine or manufacture a fresh state.

## 5. Interim operational posture (current implementation)

Until an independently protected witness or fully governed epoch mechanism exists:

- Treat restoration of an older or provenance-uncertain SQLite backup into the active state path as **unsupported for resuming signed submissions**.
- Keep the broker stopped after any suspected rollback, replacement, snapshot restore, or uncertain recovery.
- Do not delete or reset the active database, copy a backup over it, or create an empty database to recover capacity.
- Preserve the original database and backup copies for controlled investigation.
- A successful `quick_check`, matching file permissions, or a successful online backup/restore test is not a freshness proof.
- Continue using only synthetic fixtures. No host recovery drill, production restore, permanent witness service, paid dependency, or customer-source operation is authorized by this design proposal.

This is an operational warning, not an automated safeguard: the current code does not yet detect stale valid backups.

## 6. Required implementation and validation gates

Before implementing Option A, specify and review:
- witness API and trust model as specified in `docs/monotonic-witness-protocol-contract.md`; independent administration, identity, credential storage, availability, durability, retention, and backup/restore assumptions;
- exact canonical record format and cryptographic binding to approval payload, epoch, request ID, nonce, and broker identity;
- crash ordering and idempotent reconciliation for witness-success/local-commit-failure and local-commit-success/response-loss;
- authenticated checkpoints and proof format; protection against witness rollback, equivocation, replay, and credential compromise;
- explicit quarantine, operator visibility, recovery authorization, and audit evidence;
- bounded outage behavior and safe handling of witness capacity limits.

Required synthetic tests:
- take backup A, accept approval B, restore A, and prove B is rejected or broker remains quarantined;
- restore a current backup and prove accepted approvals remain rejected;
- witness unavailable, malformed, unauthenticated, rolled back, or equivocating: submissions stay disabled;
- crash after witness append but before SQLite commit; restart must reconcile safely without discarding witness evidence;
- crash after SQLite commit but before response; retry must not create a second acceptance;
- missing witness records, mismatched epoch, missing local records, altered proof, and corrupted checkpoint all fail closed;
- same-host sidecar rollback does not pass as independent freshness evidence;
- read-only status/result behavior remains available only subject to existing authorization and safe state exposure;
- no test uses real customer source, permanent keys, paid services, or production infrastructure.

## 7. Decision requested for a later implementation batch

Recommended direction: **Option A, independent monotonic witness**, with fail-closed quarantine whenever reconciliation is unavailable or ambiguous. Keep Option B as a separate governed recovery path, not as an automatic fallback.

This document does not approve selecting a provider, creating a hosted witness, storing a permanent key, changing the signed protocol, migrating SQLite, running a host restore drill, or enabling production/customer-source operation. Those require separate scoped decisions and security review.
