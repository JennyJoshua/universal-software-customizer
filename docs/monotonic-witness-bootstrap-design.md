# Monotonic witness bootstrap — legacy replay-ledger enrollment

**Status:** Design proposal only. No witness provider, migration, trust-epoch cutover, key rotation, or production recovery is authorized.
**Parent contract:** Monotonic witness protocol and crash-consistency contract.
**Current implementation reviewed:** Stage 1 broker and SQLite state store on main as of 3 Dec 2026.

## 1. Why bootstrap is a separate gate

The current broker is witness-free. Introducing a new, empty witness while the broker already has consumed approvals would create an unsafe initialization ambiguity: the witness would know nothing about the historical replay ledger.

The current SQLite schema stores three separate sets:

- jobs.approval_id (with its existing legacy job_id);
- seen_nonces.nonce;
- seen_requests.request_id.

The current broker generates job IDs with random UUIDs. The SQLite schema does not persist the exact canonical signed approval payload digest, the original protocol-v2 request-to-nonce-to-job association, or enough signed-envelope fields to reconstruct that digest. Request IDs and nonces are separate tables; they are not linked to each other or to a particular job row.

Consequently, existing rows cannot honestly be converted into full new-format witness claim records. A bootstrap must preserve the legacy identifier sets without inventing missing associations or pretending that the original signed payload digest is known.

**Non-negotiable rule:** a non-empty legacy replay ledger must never be paired with an empty witness and then marked fresh.

## 2. Required bootstrap preconditions

Before any future bootstrap operation:

1. Stop the broker and disable all signed submissions; no concurrent writes are allowed during inventory.
2. Take a consistent SQLite backup using the supported online backup mechanism; verify schema version and SQLite integrity.
3. Read the complete contents of the supported schema, including every job approval ID and legacy job ID, every nonce tombstone, and every request-ID tombstone. Do not infer missing associations.
4. Record the schema version, broker identity, configured approval-key fingerprint, intended trust epoch, and inventory counts.
5. Canonicalize the inventory deterministically and compute a digest over the complete inventory.
6. Confirm the selected witness is independently administered and durably empty for this broker/epoch, or already contains the exact same bootstrap operation for an idempotent retry.

If the schema is unsupported, any read is incomplete, integrity fails, the inventory changes during capture, or the witness contains unexpected records, remain disabled and quarantined. Never initialize an empty witness as a workaround.

## 3. Legacy reservation inventory

The bootstrap inventory must represent the three historical uniqueness domains separately:

| Legacy reservation type | Source | Required retained information |
|---|---|---|
| approval_id | jobs | Original approval ID and legacy job ID |
| nonce | seen_nonces | Original nonce |
| request_id | seen_requests | Original request ID, including IDs consumed by state-changing cancel requests |

The inventory must also include:

- broker identity and trust epoch;
- source SQLite schema version;
- exact counts for jobs, approval IDs, nonces, and request IDs;
- a deterministic digest of the sorted, canonical inventory;
- a bootstrap ID derived from a versioned, domain-separated canonical representation of broker ID, epoch, schema version, and inventory digest.

Do not claim that a legacy reservation is a new-format signed claim. It is a historical identifier reservation imported from the pre-witness ledger. Do not manufacture a payload digest, nonce/request association, approval timestamp, or witness acceptance time for it.

## 4. Witness bootstrap operation

A future witness API should provide one atomic, idempotent bootstrap operation, conceptually:

    bootstrap_legacy_ledger(broker_id, trust_epoch, bootstrap_id, inventory_digest, reservations)

Required behavior:

- Accept only an authorized broker identity and epoch.
- Accept only when the witness has no existing claim or legacy reservation history for that broker/epoch, except an exact retry of the same bootstrap ID and identical inventory digest.
- Validate every reservation type and identifier digest, reject duplicates within each uniqueness domain, and validate the inventory count/digest.
- Append the complete legacy reservation set atomically; never expose a partially imported history as a valid checkpoint.
- Return an authenticated checkpoint that commits to the bootstrap manifest and every imported reservation in deterministic order.
- Return the exact original checkpoint on an exact retry; reject a different bootstrap ID, inventory digest, count, or reservation set.
- Never support a reset, truncate, delete, or overwrite operation as a bootstrap recovery shortcut.

Identifier values may be stored directly or as domain-separated digests, subject to the witness privacy and collision analysis. If digests are used, all later uniqueness checks must use the identical versioned derivation. The bootstrap manifest must retain the original legacy job ID for each approval ID so existing status/result references are not silently rewritten.

## 5. Verification and activation sequence

The broker must remain stopped or signed-submission-disabled until all steps complete:

1. Freeze the legacy SQLite inventory and compute the canonical manifest.
2. Submit the one-time bootstrap operation to the independently administered witness.
3. Read back the complete authenticated reservation history through the returned checkpoint.
4. Prove exact set equality between the frozen SQLite inventory and the witness legacy reservations; verify counts, uniqueness, order, checkpoint continuity, and bootstrap manifest digest.
5. Re-open or revalidate the local database against the same frozen snapshot identity; any change invalidates the bootstrap attempt.
6. Persist the witness bootstrap/checkpoint reference using a separately reviewed schema migration and durable transaction.
7. Only after a qualified review confirms the complete protocol, migration, key/epoch binding, and recovery path may the broker be considered for an explicit owner-authorized activation.

A mismatch, incomplete page, unexpected witness row, lost bootstrap outcome, or uncertain local commit must leave the broker disabled. Exact bootstrap retries must reuse the same bootstrap ID and manifest; they must not start a new empty witness history.

## 6. Legacy and new-format coexistence

- Preserve existing random legacy job IDs and their job metadata. Do not rewrite them merely to make them resemble deterministic new IDs.
- Preserve every legacy approval ID, nonce, and request ID as consumed for the lifetime of the trust epoch.
- New signed submissions use the deterministic, versioned job/claim identity rules in the parent contract and are appended as normal claim records.
- The witness must enforce uniqueness across both legacy reservations and new claims. A new claim that collides with any imported legacy approval ID, nonce, or request ID must be rejected.
- A future SQLite schema must distinguish legacy reservation references from new-format claim records. The migration must be explicit, backed up, tested, and separately approved.
- The trust epoch must be bound to the configured approval-key fingerprint through separately governed broker/witness configuration. The current signed payload contains key_id, but does not contain a standalone trust_epoch field. Do not assume the epoch is cryptographically bound until the key-to-epoch mapping and rotation rules are specified and reviewed.

## 7. Failure and recovery cases

| Case | Required behavior |
|---|---|
| Legacy ledger is empty and witness is empty | Bootstrap may proceed only after the same inventory/checkpoint verification |
| Legacy ledger is non-empty and witness is empty | Import the complete legacy reservation set before activation |
| Witness bootstrap succeeds but response is lost | Retry exact bootstrap ID/manifest and recover the same checkpoint |
| Witness contains a partial or unexpected history | Quarantine; no reset or overwrite |
| SQLite changes after inventory capture | Abort bootstrap; recapture only while submissions remain disabled |
| Imported reservation is missing or duplicated | Quarantine; preserve witness history |
| Local migration commit fails after witness bootstrap | Keep broker disabled; reconcile and preserve the imported reservations |
| Trust epoch or approval-key fingerprint is ambiguous | Do not activate; require explicit key/epoch governance decision |
| Legacy inventory cannot be completely enumerated | Do not activate witness mode under that epoch; require a separately governed epoch invalidation/re-key plan or remain disabled |

## 8. Decisions still required

Before implementation, the owner and qualified security reviewer must decide:

- witness provider, independent administration, credential storage, durability, backup/restore, and recovery ownership;
- the exact legacy-reservation wire format and whether values or domain-separated digests are stored;
- trust-epoch definition and its binding to the current key_id fingerprint;
- key rotation, revocation, emergency disablement, and old-key rejection;
- SQLite schema migration, bootstrap manifest storage, and rollback handling;
- whether a witness claim without a local job always requires operator intervention (the conservative interim posture is quarantine);
- capacity, retention, privacy, audit, monitoring, and incident response.

## 9. Explicit non-authorization

This design does not select or provision a witness, rotate keys, alter protocol-v2 signatures, migrate SQLite, change broker runtime, authorize host installation, run a real restore drill, or enable customer-source execution. The current broker remains witness-free and cannot automatically detect a structurally valid stale SQLite backup. Phase 6 remains unaccepted.


## 10. Bounded staged transfer

The companion proposal `docs/witness-bounded-legacy-bootstrap-design.md` resolves the bounded-transfer requirement with a manifest-bound staging state machine, ordered idempotent chunks, atomic finalization, authenticated status/retry behavior, and expiry cleanup restricted to incomplete staging data. It is design-only: no provider, chunk limits, migration, bootstrap, or activation is authorized. Until a complete finalized checkpoint is verified against the same frozen SQLite snapshot, the broker remains disabled.
