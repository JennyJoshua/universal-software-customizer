# Monotonic witness — protocol and crash-consistency contract

**Status:** Design contract only; not an implementation or provider selection.
**Parent design:** `docs/rollback-resistant-restore-design.md`
**Scope:** Synthetic Stage 1 signed-submission replay protection.
**Current limitation:** The broker currently has no independent freshness authority. This contract does not change that fact.

## 1. Purpose and non-goals

The witness is an independent authority for the irreversible consumption of a signed approval. It exists to prevent a structurally valid but stale SQLite backup from making a previously consumed approval usable again.

The witness is not a build executor, approval issuer, identity provider, customer-data store, artifact registry, or release authority. It does not decide whether a human consented. It does not replace signature verification, requester authorization, local transaction integrity, or audit governance.

No provider, hosting platform, paid service, permanent key, credential format, protocol version, database migration, or production deployment is selected or authorized here.

## 2. Required trust and failure assumptions

The witness is useful only if its administrative identity, credentials, durable storage, backup/restore process, and recovery authority are independent of the broker SQLite rollback domain. A second file, database, container, or process on the same host is not an independent witness.

The witness must:
- authenticate the broker and authorize it for one explicit broker identity and trust epoch;
- serialize competing claims and enforce uniqueness atomically;
- retain immutable consumption records for the full lifetime of the approval trust epoch;
- expose authenticated, ordered checkpoints and complete record reconciliation (or an equivalent verifiable proof);
- reject rollback, truncation, equivocation, stale checkpoints, and conflicting claims;
- make outages, timeouts, malformed responses, and ambiguous outcomes fail closed;
- retain sufficient audit evidence without storing private signing keys, full source trees, or unnecessary customer content.

The witness is itself a security-critical component and requires an independent threat model, operational ownership, backup/recovery design, monitoring, and qualified review before use.

## 3. Canonical claim record

A claim binds one approval consumption to one exact broker submission. The canonical record must include at least:

| Field | Requirement |
|---|---|
| `record_version` | Explicit schema version; unknown versions rejected |
| `broker_id` | Stable, separately provisioned broker identity |
| `trust_epoch` | Current approval-key generation/epoch |
| `sequence` | Witness-assigned strictly increasing sequence |
| `claim_id` | Deterministic, immutable identifier derived from the broker/epoch, stable job identity, request ID, and authenticated requester UID |
| `job_id` | Deterministic identifier derived from the broker/epoch and exact canonical signed approval payload digest |
| `approval_id` | Unique within the applicable trust epoch |
| `nonce` | Unique within the applicable trust epoch |
| `request_id` | Submission-envelope request identifier; not covered by the current approval signature |
| `payload_digest` | Digest of the exact canonical signed approval payload |
| `requester_uid` | Authenticated local requester identity observed by broker |
| `claimed_at` | Witness-assigned time for audit only; never the sole freshness control |

Canonicalization must be deterministic and versioned. The witness must calculate or independently verify the payload digest from the canonical bytes supplied by the broker; it must not trust an arbitrary digest without validating the binding. Private keys and raw signatures should not be copied into the witness unless a separately reviewed requirement proves this necessary.

### Stable identity and retry derivation

The broker must not use a random UUID or process-memory-only value for either `job_id` or `claim_id`. A process crash must not make the identity of an already-reserved approval impossible to reconstruct. Derive both identifiers deterministically from versioned, domain-separated canonical JSON inputs:

- `job_id`: SHA-256 over the ASCII domain label `usc-job-id-v1` followed by a NUL byte (`0x00`) and canonical JSON containing `broker_id`, `trust_epoch`, and `payload_digest`.
- `claim_id`: SHA-256 over the ASCII domain label `usc-claim-id-v1` followed by a NUL byte (`0x00`) and canonical JSON containing `broker_id`, `trust_epoch`, the derived `job_id`, `request_id`, and authenticated `requester_uid`.

Encode the resulting digest in a versioned, unambiguous textual form. Canonical JSON must use sorted keys, fixed separators, UTF-8, and reject non-finite or unsupported values. These derivations are protocol requirements, not a decision about the final wire encoding; any change requires a versioned contract update. The witness independently recomputes and validates the identifiers before appending a claim.

The current protocol-v2 `request_id` is an envelope field and is not part of the signed approval payload. An exact transport retry must therefore reuse the original request ID. If the client cannot recover it after a restart, the broker must not mint a new claim or job: it must reconcile the witness history by the signed approval identity (`approval_id`/`nonce`) and exact payload digest, recover the original witness record/job identity if present, or remain quarantined/return a consumed-approval conflict. A different request ID must never turn an already consumed approval into a second job. Startup reconciliation must be able to preserve an orphaned witness claim as consumed without inventing a successful job.

The witness enforces uniqueness for each of `(broker_id, trust_epoch, approval_id)`, `(broker_id, trust_epoch, nonce)`, and `(broker_id, trust_epoch, request_id)`. A conflict involving a different claim or payload is rejected and audited. An exact retry of the same claim returns the original immutable record and sequence; it never creates a second consumption record.

## 4. Minimal logical API contract

Names below are conceptual and do not prescribe HTTP, RPC, database technology, or a vendor API.

### `claim_consumption(record)`

Atomically append an immutable claim if all uniqueness and authorization checks pass.

Possible outcomes:
- `CLAIMED`: new record durably appended; return its authenticated record and checkpoint.
- `EXACT_REPLAY`: exact same claim already exists; return the original record, without appending.
- `CONFLICT`: one or more unique identifiers already belong to a different claim.
- `UNAUTHORIZED`: broker identity, epoch, or policy is not authorized.
- `UNAVAILABLE_OR_UNKNOWN`: caller cannot determine whether append committed.

A timeout is never interpreted as rejection. The broker must query/retry with the exact same claim identity; it must not generate a new job/claim identity to bypass an ambiguous outcome.

### `read_checkpoint(broker_id, trust_epoch)`

Returns an authenticated checkpoint containing at least the broker identity, epoch, highest committed sequence, record count, checkpoint version, and a cryptographic commitment to the ordered claim history. The response must be authenticated independently of the SQLite database.

### `read_claims(after_sequence, through_checkpoint)`

Returns every claim in the requested bounded range, with continuity and integrity proofs sufficient to detect omission, duplication, reordering, truncation, and equivocation. Pagination must bind every page to the same checkpoint. A high-watermark alone is insufficient.

### `health()`

Returns authenticated availability and the current epoch/checkpoint identity. A healthy response is not a substitute for reconciliation and does not authorize submissions by itself.

There is no ordinary operator API to clear history, reset a sequence, delete a claim, roll back a checkpoint, or mark an unverified database fresh.

## 5. Broker-side submission ordering

The future implementation must use this order:

1. Authenticate the local peer and validate the complete request envelope.
2. Verify the Ed25519 signature, key fingerprint, expiry, signed-field binding, policy, and all existing limits locally.
3. Compute `payload_digest` from the exact canonical signed approval payload. Derive `job_id` and `claim_id` deterministically using the versioned, domain-separated formulas in Section 3. Do not depend on an in-memory pending value or random identifier for crash recovery.
4. Ask the witness to atomically claim the approval, nonce, and request ID. The witness independently validates the deterministic identifiers and payload binding.
5. Only after receiving an authenticated `CLAIMED` or exact matching `EXACT_REPLAY` result, begin the local SQLite transaction.
6. Atomically persist the job, request-ID tombstone, approval-ID tombstone, nonce tombstone, and witness claim reference/checkpoint data.
7. Commit SQLite durably.
8. Return accepted only after both witness claim and local transaction are confirmed durable.

This ordering deliberately prefers a consumed approval with no local job over a local job whose replay protection can later disappear. It can reduce availability, but it must not reopen replay.

The witness claim is an irreversible reservation/consumption event, not proof of human consent and not, by itself, a user-visible successful job acceptance.

## 6. Crash and ambiguous-outcome rules

| Failure point | Required result |
|---|---|
| Before witness request | No claim exists; retry may begin normally |
| Witness rejects conflict/authorization | No local job; reject request |
| Witness commits, response is lost | Treat outcome as unknown; query/retry exact same claim identity |
| Witness claim exists, SQLite transaction never starts or rolls back | Quarantine submissions; reconciliation must preserve the witness claim as consumed, even if no job exists |
| SQLite commit succeeds, response is lost | Never create a second job; reconcile witness and local state, then expose the original job through an authenticated recovery/status path |
| Witness unavailable at startup | State remains unverified; signed submissions disabled |
| SQLite is ahead of witness or contains an unrecognized claim | Quarantine; do not silently repair by deleting local records |
| Witness checkpoint regresses, changes identity, or cannot prove continuity | Quarantine; signed submissions disabled |
| Broker restarts with pending/ambiguous claim | Reconstruct deterministic identities from the same signed payload and original request ID, then reconcile exact claim; if the original request ID is unavailable, reconcile by signed approval identity and payload digest; never mint a replacement claim/job |
| Client retries the same approval with a different request ID | Treat approval/nonce as already consumed; recover the original witness record only through authenticated history/reconciliation, or fail closed; never create a second job |

If a witness claim has no corresponding local job because the local transaction failed, recovery must still persist a durable local replay tombstone (or an equivalent separately reviewed consumed-claim record) before the broker can leave quarantine. It must not invent a successful job. Whether recovery may automatically reconcile such claims or requires an operator decision is an explicit implementation and governance decision; either way, the claim remains consumed.

## 7. Startup and restore reconciliation

A future broker must start in `UNVERIFIED` and keep signed submissions disabled.

It may enter `VERIFYING` only after authenticating the witness and obtaining a stable checkpoint. It must then:
1. validate local SQLite schema, ownership, permissions, and structural integrity;
2. retrieve and verify the complete witness claim history through the checkpoint, including pagination continuity;
3. prove every witness claim is represented locally by the exact consumed identifiers and matching payload digest/epoch;
4. prove every local witness reference belongs to the authenticated witness history;
5. detect local omissions, extra/conflicting records, duplicate identifiers, epoch mismatch, checkpoint rollback, witness equivocation, and incomplete reads;
6. reconcile only by preserving or adding consumed tombstones; never remove witness claims to fit local state;
7. record an auditable reconciliation result and checkpoint identity.

Only a complete, authenticated, unambiguous match may reach `FRESH`. Any failure, missing record, unsupported version, unavailable witness, or uncertain result enters `QUARANTINED`. No fallback to local-only operation is permitted.

A restored backup that predates a later witness claim must fail reconciliation even if SQLite `quick_check` returns `ok`.

## 8. Security properties and limits

The design aims to provide:
- replay resistance across rollback of the broker SQLite database;
- atomic uniqueness of approval, nonce, and request identifiers at the witness;
- detectable witness-history truncation or equivocation, subject to the chosen authenticated checkpoint/proof construction;
- fail-closed behavior during witness outage or ambiguous recovery.

It does not automatically provide:
- human identity, informed consent, delegated authority, or reviewer independence;
- protection against compromise of both broker and witness administration;
- availability during witness outage;
- protection against a malicious host root/kernel controlling the broker process;
- secure erasure, unlimited retention, or legal compliance;
- customer-source execution authorization or release approval.

A single witness administrator able to rewrite history, replace signing keys, and roll back backups defeats the intended independence. Qualified external review is required to assess whether the actual deployment meets the trust assumptions.

## 9. Required synthetic acceptance tests

Before runtime integration, implement tests using a deterministic fake witness with explicit fault injection:

1. New valid claim is appended exactly once and bound to the exact payload digest, epoch, broker, job, approval, nonce, and request.
2. Exact retry returns the same claim/sequence; changed payload or any conflicting identifier is rejected.
3. Two concurrent claims for the same approval, nonce, or request ID cannot both succeed.
4. Witness append followed by lost response is resolved by exact retry without duplicate consumption.
5. Witness append followed by local SQLite rollback leaves the approval consumed and forces quarantine/reconciliation.
6. Local commit followed by response loss never creates a second job.
7. Backup A, then claim B, then restore A: startup detects missing B and remains quarantined; B cannot be resubmitted.
8. Current backup with matching witness checkpoint starts fresh and still rejects replay.
9. Missing, duplicated, reordered, truncated, altered, stale, or cross-epoch witness pages fail closed.
10. Witness outage, authentication failure, malformed response, conflicting checkpoint, sequence regression, or equivocation disables submissions.
11. Local extra records and witness extra records are detected and handled without deleting consumption history.
12. Same-host sidecar/database rollback cannot satisfy witness authentication or reconciliation.
13. Read-only status/result behavior retains existing peer authorization and does not mutate replay state.
14. No test uses customer source, permanent production keys, paid infrastructure, external provider credentials, or production data.

### Synthetic SQLite recovery model evidence (test-local only)

`tests/test_monotonic_witness_model.py` now includes a test-local SQLite model using Python's `sqlite3` transaction and backup APIs alongside the in-memory fake witness. It exercises:

- witness append with a lost response followed by exact retry and one local job;
- witness claim followed by SQLite rollback, durable consumed-tombstone preservation, no fabricated job, and continued quarantine;
- SQLite commit followed by lost response, restart reconciliation, and recovery of the original job without duplicate creation;
- restoring a valid but stale SQLite backup that predates a later witness claim, detection of the missing claim, and quarantine;
- restoring a current backup that matches witness history, successful synthetic freshness reconciliation, and replay-safe retry.

These tests validate only the behavior of this deliberately simplified model. They do not call the production broker, use the production SQLite schema, implement a witness provider, verify cryptographic checkpoint signatures, or establish crash/power-loss durability on a host. In particular, the model's automatic insertion of a missing consumed tombstone is a test fixture policy; it does not authorize automatic production recovery. The model deliberately remains quarantined when a witness claim has no matching local job.

### Synthetic checkpoint validation evidence (test-local only)

The synthetic reconciliation model now validates the checkpoint envelope before comparing local SQLite state: expected broker and trust epoch, complete record list, record count/high-watermark consistency, contiguous sequence numbers, ordered-history digest, deterministic job/claim identity derivation, and uniqueness of claim/approval/nonce/request identifiers. Test mutations for truncation, reordering, duplication, altered payloads/digests, sequence/count mismatch, malformed responses, cross-epoch/cross-broker records, witness outage, and unexplained local extras all require `QUARANTINED`.

This is validation of an unsigned in-memory test fixture only. Its history digest is not an authenticated checkpoint signature or proof against an independently compromised witness. The tests do not establish protection against real witness rollback, equivocation, credential compromise, or provider faults.

### Synthetic pagination and checkpoint-continuity evidence (test-local only)

The test model now exercises bounded claim-history pages tied to one checkpoint identity. It requires exact cursor continuity, monotonically increasing per-record sequences, page-size bounds, non-empty progress before the checkpoint high-watermark, stable checkpoint sequence/digest across pages, and complete-history count/digest verification. Synthetic fault cases cover omitted, duplicated, reordered, empty, incorrectly cursor-bound, and checkpoint-mismatched pages, plus a witness head that advances during reconciliation. Each ambiguous or incomplete read remains quarantined.

This is a deterministic in-memory model, not an authenticated pagination protocol or a real witness API. It does not prove resistance to a malicious witness administrator, cryptographic equivocation, or rollback of witness storage.

## 10. Decisions still required before implementation

A separate owner decision and security review are required for:
- whether the independent witness is acceptable as a new trust dependency;
- provider/hosting and independent administrative ownership;
- broker authentication and witness response/checkpoint cryptographic construction;
- key custody, rotation, revocation, emergency disablement, and trust-epoch lifecycle;
- retention, backup, restore, availability, capacity, privacy, and audit obligations;
- local schema changes and the exact recovery behavior for witness claims without local jobs;
- operational monitoring, incident response, and dedicated-host validation.

Until those decisions are made and the implementation is reviewed, the current broker remains witness-free and cannot automatically detect a structurally valid stale SQLite backup. Keep customer-source execution, host recovery drills, production operation, and release disabled.

## 11. Initial witness enrollment

The first witness activation must also satisfy the legacy replay-ledger bootstrap design in [docs/monotonic-witness-bootstrap-design.md](monotonic-witness-bootstrap-design.md). The current schema stores approval IDs, nonce tombstones, and request IDs in separate sets; it does not retain enough signed-envelope data to reconstruct full new-format claims for historical rows. An empty witness must never be treated as fresh while any legacy replay identifiers exist.


## 10. Broker identity and trust-epoch design reference

The companion proposal `docs/witness-broker-identity-and-trust-epoch-design.md` defines the recommended broker identity lifecycle, protocol-v2 compatibility boundary, witness-authoritative epoch assignment, atomic key/epoch rotation, revocation, clone/restore handling, and fail-closed rules. It is design-only and does not provision identities, credentials, keys, or runtime behavior. In particular, protocol v2 signs `key_id` but not `trust_epoch`; epoch authorization is therefore enforced by the independently authenticated witness enrollment tuple until a separately reviewed future protocol version adds a signed epoch field.


## 11. Authenticated checkpoint and history integrity design reference

The companion proposal `docs/witness-checkpoint-authentication-design.md` specifies the required signed checkpoint envelope, separate trust roles, append-only Merkle-log commitment, inclusion/consistency proofs, bounded page completeness, key rotation, and independent anti-equivocation observation. It is a design proposal only; no algorithm, library, provider, monitor, key, credential, or runtime integration is selected or authorized. A checkpoint signature alone does not prevent a malicious witness from signing conflicting histories.


## 12. Claim lookup and orphan recovery design reference

The companion proposal `docs/witness-claim-lookup-and-orphan-recovery-design.md` specifies authenticated, read-only claim lookup by deterministic claim/approval/nonce/request identifiers; exact retry semantics; bounded lookup and absence proofs; durable pending-operation states; and consumed-without-job handling. It does not authorize runtime recovery or permit an operator to unconsume a claim. The current broker remains witness-free and synthetic-only.


## 13. Legacy bootstrap and reconciliation design reference

The companion proposal `docs/monotonic-witness-bootstrap-design.md` defines the canonical legacy reservation inventory, frozen schema-v2 snapshot, deterministic manifest/bootstrap identity, bounded staged chunk transfer, atomic finalization, authenticated read-back proof, exact set reconciliation, and migration/cutover boundary. The companion `docs/witness-bounded-legacy-bootstrap-design.md` specifies chunk ordering, idempotent retries, non-final staging states, finalization, and safe expiry cleanup. Legacy approval IDs remain paired only with their original legacy job IDs; nonce and request tombstones remain separate because the current schema does not preserve their associations. An empty inventory still requires a witnessed bootstrap marker. Bootstrap success alone never establishes `FRESH`, and no Stage 0 design authorizes runtime migration or activation.


## 14. Retention, capacity and recovery governance design reference

The companion proposal `docs/witness-retention-capacity-and-recovery-governance.md` defines immutable per-epoch retention, separate capacity domains, fail-closed admission control, bounded operational metrics, independent anti-equivocation monitoring, witness backup/restore freshness checks, privacy/access controls, incident response and multi-person quarantine recovery. It intentionally sets no numeric production limits and authorizes no expiry, deletion, provider, credentials, migration or runtime integration. Owner decisions and qualified security review remain required; the broker remains witness-free.
