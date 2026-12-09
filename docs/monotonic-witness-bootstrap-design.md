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

The witness uses a bounded staged protocol rather than requiring the entire inventory in one unbounded request. The conceptual operations are `begin_bootstrap(manifest)`, `upload_bootstrap_chunk(...)`, and `finalize_bootstrap(...)`; the complete state machine and retry/expiry rules are specified in Section 11 and `docs/witness-bounded-legacy-bootstrap-design.md`.

Only finalization is the atomic publication point: all typed legacy reservations and the bootstrap-complete event become active together, and only then may the witness issue the finalized checkpoint. Staging chunks are temporary, authenticated but non-final, and cannot be used as evidence of consumed reservations or broker freshness.

The witness accepts only an authorized broker identity and epoch, validates the complete manifest and each chunk independently, rejects duplicates across every uniqueness domain, and requires an otherwise empty target broker/epoch. Exact retries return the original session, chunk acknowledgement, or finalized receipt; changed retries conflict. No reset, truncate, delete, overwrite, or force-empty operation is permitted.

Identifier values may be stored directly or as domain-separated digests, subject to the witness privacy and collision analysis. If digests are used, all later uniqueness checks must use the identical versioned derivation. The bootstrap manifest must retain the original legacy job ID for each approval ID so existing status/result references are not silently rewritten.

## 5. Verification and activation sequence

The broker must remain stopped or signed-submission-disabled until all steps complete:

1. Freeze the legacy SQLite inventory and compute the canonical manifest.
2. Begin the exact manifest-bound staging session and upload every bounded chunk in canonical order, resolving lost acknowledgements by exact retry.
3. Finalize the same bootstrap ID/manifest, then read back the complete authenticated reservation history through the finalized checkpoint.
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


## 9. Canonical legacy inventory and manifest

The inventory is a typed set of historical reservations, not a reconstruction of old submission events. Version 1 contains exactly these logical fields before derived identifiers are added:

```json
{
  "inventory_version": 1,
  "canonicalization_id": "usc-legacy-json-v1",
  "approval_key_fingerprint": "<enrolled approval-key fingerprint>",
  "chunking_profile_version": "usc-bootstrap-chunks-v1",
  "expected_chunk_count": 0,
  "broker_id": "<stable broker identity>",
  "trust_epoch": "<witness-authorized epoch>",
  "source_schema_version": 2,
  "counts": {
    "jobs": 0,
    "approval_reservations": 0,
    "nonce_reservations": 0,
    "request_reservations": 0
  },
  "total_reservation_count": 0,
  "total_canonical_byte_length": 0,
  "approval_reservations": [],
  "nonce_reservations": [],
  "request_reservations": []
}
```

The example is illustrative; arrays contain every row from the frozen source database. The manifest excludes derived `inventory_digest` and `bootstrap_id` while those values are being calculated, avoiding a circular digest.

Canonicalization requirements:

- UTF-8 JSON, sorted object keys, fixed separators, no insignificant whitespace, and rejection of duplicate object keys, non-finite values, invalid UTF-8, unsupported types, and empty identifiers.
- Preserve identifier strings exactly as stored. Do not trim, case-fold, normalize Unicode, or otherwise transform identifiers during import.
- Sort approval reservations by the UTF-8 byte sequence of `approval_id`, then `legacy_job_id`; sort nonce and request reservations independently by UTF-8 byte sequence. Do not use locale-dependent ordering.
- Reject duplicate approval IDs, legacy job IDs, nonces, or request IDs. In schema v2, the number of job rows and approval reservations must match because each job has one unique, non-null approval ID. A mismatch is an inventory-integrity failure.
- Counts are computed from the actual arrays and must exactly match the source row counts. Do not infer associations between approval, nonce, and request reservations.
- Include every `seen_requests` row, including identifiers consumed by state-changing management operations such as cancel. The legacy schema does not reliably identify which request belongs to which approval or nonce.
- Include no profile, source snapshot, source contents, raw signature, private key, or unrelated job metadata. Preserve only the legacy job ID needed to keep existing job references stable.

Calculate the manifest digest as SHA-256 over the ASCII domain label `usc-legacy-inventory-v1`, one NUL byte, and the canonical UTF-8 manifest bytes. Derive `bootstrap_id` using a separate domain label `usc-legacy-bootstrap-v1`, one NUL byte, and canonical JSON containing only `broker_id`, `trust_epoch`, `source_schema_version`, `inventory_version`, and `inventory_digest`. Encode both digests in a versioned, unambiguous textual form. The witness independently recomputes both values; it never trusts client-supplied digests without validating the complete manifest.

This deterministic manifest encoding is a bootstrap contract, not a new signed approval format. A future incompatible encoding requires a new inventory version.

## 10. Snapshot capture and freeze barrier

The supported current source is the durable SQLite schema version 2 only. In-memory broker state is not eligible for bootstrap. An unsupported schema, schema version 0/newly initialized empty database, missing database, or inability to establish the intended broker identity and approval-key fingerprint is not evidence of an empty historical ledger.

The capture procedure must:

1. Stop the broker service and prevent restart or new signed submissions for the full capture/bootstrap interval. Confirm no broker process retains an open write connection.
2. Verify the database and parent directory ownership, file type, link count, and private permissions using the existing state-store rules; reject symlinks and unsafe paths.
3. Create a consistent SQLite online backup to a separately protected staging location. Do not copy a live database file with ordinary file-copy semantics.
4. Run schema/version validation and SQLite integrity checks against the backup. Structural integrity is necessary but is not a freshness proof.
5. Read all relevant rows from the backup in one read transaction and construct the canonical inventory. Require complete query results and exact count agreement.
6. Re-read the relevant rows from the immutable backup and require the same canonical inventory digest. If the source database was allowed to change or the two inventories differ, abort and recapture only while submissions remain disabled.
7. Record the source schema version, broker ID, configured approval-key fingerprint, intended trust epoch, counts, inventory digest, bootstrap ID, capture operator, and backup reference in the controlled bootstrap audit record.

The canonical inventory digest identifies the replay reservations, not the SQLite file bytes. SQLite file hashes may be retained as diagnostic evidence but must not replace the canonical inventory digest.

A fresh schema with zero rows is not automatically an empty historical ledger. The operator must establish that the database is the intended broker state store and that it has not been replaced, reset, or restored from an unknown point. If provenance is uncertain, remain quarantined.

## 11. Bounded staged witness bootstrap and outcomes

The bootstrap is one logical transaction identified by one immutable `bootstrap_id` and manifest digest, but a large inventory must be transferred through bounded staging. The detailed state machine, chunk contract, staging expiry, and fault matrix are specified in `docs/witness-bounded-legacy-bootstrap-design.md`.

The conceptual operations are:

1. `begin_bootstrap(manifest)`: authenticate and authorize the exact broker/epoch/key tuple; validate the canonical manifest, counts, byte length, inventory digest, bootstrap ID, snapshot identity, and server-enforced chunk profile; create one durable staging session. Exact retry returns the same session. A conflicting manifest is rejected.
2. `upload_bootstrap_chunk(bootstrap_id, manifest_digest, chunk)`: upload contiguous, ordered, bounded chunks. Each chunk binds its zero-based index, canonical sort boundaries, per-type and total record counts, encoded byte length, chunk digest, manifest digest, and ordered reservation records. The witness independently recomputes every digest, boundary, count, and uniqueness check. Exact retry of identical bytes is idempotent; same-index changed bytes conflict. A lost acknowledgement must be resolved by retrying that exact chunk or authenticated status lookup before advancing.
3. `finalize_bootstrap(bootstrap_id, manifest_digest)`: allow finalization only after every expected chunk is present exactly once and the reconstructed inventory matches the complete manifest. Atomically publish all legacy reservation leaves plus the bootstrap-complete event and signed checkpoint at one durable commit point. No partial staging state may appear as active history.

Witness-side states are `ABSENT`, `STAGING`, `READY_TO_FINALIZE`, `FINALIZED`, and `ABORTED_EXPIRED`. Only a verified `FINALIZED` state can contribute to later reconciliation. Staging, ready-to-finalize, and expired states are never active replay history and never establish `FRESH`.

The manifest binds the broker ID, trust epoch, approval-key fingerprint, source schema version, canonicalization identifier, inventory digest, all per-domain counts, total reservation count, total canonical reservation byte length, expected chunk count, and a versioned server-enforced chunking profile. The companion chunking contract defines deterministic typed ordering, length-prefix framing, and byte accounting. The source snapshot identity is the tuple of broker/epoch/schema version and canonical inventory digest; a raw SQLite file hash may be retained for diagnostics but is not the replay-inventory identity. Numeric chunk sizes, byte limits, staging duration, and quotas remain open until measured and separately reviewed; clients cannot raise server limits.

The witness must accept the first bootstrap only when that broker/epoch has no prior claims, legacy-reservation, or bootstrap history, except exact retries of the same manifest/session. It must reject unexpected existing history, duplicate identifiers, cross-domain uniqueness conflicts, changed manifests/chunks, count/length/digest mismatches, and any attempt to overwrite or reset finalized state. Legacy approval-to-job mappings remain intact; no claim ID, payload digest, or missing nonce/request association is invented.

A finalized checkpoint must bind witness ID, broker ID, trust epoch, bootstrap ID, inventory digest, source schema version, approval-key fingerprint, all per-domain counts, total reservation count, tree size/root, and checkpoint-key identity. An empty inventory still requires a completed manifest and a `FINALIZED` checkpoint marker; it is not silently skipped.

Typed operation outcomes include `STAGING`, `READY_TO_FINALIZE`, `BOOTSTRAP_COMMITTED`, `EXACT_REPLAY`, `CONFLICT`, `UNAUTHORIZED`, `UNAVAILABLE_OR_UNKNOWN`, `MALFORMED`, and `ABORTED_EXPIRED`. A lost begin/chunk/finalize response is an ambiguous outcome, never proof of rejection. Recovery uses the same bootstrap ID, manifest, chunk index/bytes, and finalization identity; it never invents a replacement ID.

Incomplete staging may expire under a separately reviewed server policy. Cleanup may remove temporary chunk bytes only after proving finalization did not commit, and must retain an authenticated tombstone of bootstrap ID, manifest digest, expiry, and finalization status. If finalization status is uncertain, retain the state and fail closed. Cleanup must never delete finalized reservations, checkpoints, claims, or trust-transition events. A new attempt after expiry requires separate governance and a newly frozen inventory; it is not an ordinary retry.

## 12. Read-back proof and exact reconciliation

After bootstrap returns, the broker must read back the complete imported reservation set against the exact returned checkpoint. This read-back must use the authenticated checkpoint, consistency, inclusion, completeness, and stable-page rules in `docs/witness-checkpoint-authentication-design.md`.

The witness must expose enough typed history or an authenticated bootstrap manifest to prove all of the following:

- Every approval reservation and its original legacy job ID is present exactly once.
- Every nonce reservation is present exactly once.
- Every request reservation is present exactly once.
- No unexpected legacy reservation is present.
- Per-domain counts equal the frozen manifest counts.
- The canonical inventory digest and bootstrap ID match the frozen manifest.
- All pages belong to one checkpoint digest/tree size and are contiguous, ordered, non-overlapping, and complete.
- All reservation leaves are included in the signed checkpoint commitment; the manifest alone cannot substitute for proofs of the actual imported entries.
- The checkpoint is consistent with the broker's last independently trusted checkpoint, if one exists, and has the required independent anti-equivocation evidence.

A lookup that reports no bootstrap or no reservation must be pinned to a current authenticated checkpoint and prove completeness for the relevant index/history. A bare `NOT_FOUND`, an old checkpoint, a high-watermark, or a partial page cannot prove absence. The bootstrap recovery lookup is read-only and must not create or repair bootstrap state.

Compare exact typed sets, not only totals or aggregate hashes. Counts and a digest are useful cross-checks but cannot excuse a missing, duplicated, substituted, or extra reservation. Any mismatch, proof failure, stale checkpoint, moving checkpoint, or incomplete read leaves the broker stopped and quarantined.

## 13. Migration, cutover, and coexistence boundary

Witness bootstrap and local SQLite migration are separate durable systems; there is no distributed transaction between them. The safe ordering is therefore:

1. Keep the broker stopped and preserve the frozen backup and canonical manifest.
2. Commit or recover the one atomic witness bootstrap using the same bootstrap ID and manifest.
3. Verify the complete witness read-back and exact set equality.
4. Only then may a separately reviewed migration persist the witness identity, trust epoch, bootstrap ID, inventory digest, checkpoint reference, and local bootstrap state.
5. Verify the migrated local database against the same frozen inventory and witness checkpoint.
6. Obtain qualified security review and explicit owner authorization before any broker activation.

If the witness commits but the local migration fails, do not roll back or clear the witness. Keep the broker stopped; recover the exact bootstrap and repeat read-back/reconciliation. If the local migration appears committed but its response is lost, inspect and reconcile it; do not reinitialize the witness. If the source database changes after capture, abort the attempt and do not apply the old manifest to the changed state.

Legacy reservations remain distinguishable from new-format claims. Preserve old random job IDs and metadata; new submissions use the deterministic claim/job derivations in the parent protocol contract. The witness must enforce cross-domain uniqueness between legacy reservations and new claims. Do not rewrite historical IDs to fit the new claim schema.

A bootstrap success is not a `FRESH` state. The future broker's overall startup reconciliation must also verify the complete post-bootstrap claim history, current checkpoint continuity, broker/epoch/key binding, local consumed state, pending-operation journal, and anti-equivocation evidence. Only the fully specified future state machine may permit `FRESH`.

## 14. Required synthetic acceptance tests

Before any runtime integration, extend the fake-witness/SQLite model with deterministic test-only cases:

1. Exact manifest generation from schema-v2 jobs, approval IDs, nonce tombstones, and every request tombstone.
2. Approval-to-legacy-job mapping is preserved; no nonce/request association or payload digest is invented.
3. Request tombstones from cancel operations are included.
4. Duplicate, empty, malformed, unsupported, or invalidly encoded identifiers fail closed.
5. Approval/job, nonce, and request arrays are independently sorted deterministically and counts are recomputed.
6. Schema-v2 job and approval counts must match; mismatches and unsupported schemas are rejected.
7. In-memory state, missing database, unknown database provenance, and newly initialized schema are not mistaken for a verified empty ledger.
8. A concurrent broker write or changed snapshot invalidates the capture.
9. A non-empty inventory cannot be marked fresh against an empty witness.
10. Empty inventory still creates an idempotent bootstrap marker and checkpoint.
11. Exact bootstrap retry returns the original checkpoint and does not duplicate reservations.
12. Changed bootstrap ID, manifest, digest, counts, or reservation set conflicts; no reset or overwrite path exists.
13. Witness partial commit is never exposed as completed bootstrap.
14. Lost bootstrap response is recovered by authenticated read-only lookup/history, without a new bootstrap ID.
15. Read-back detects missing, duplicate, reordered, substituted, and unexpected reservations even when aggregate counts match.
16. Pages pinned to different checkpoints, incomplete proofs, stale checkpoints, equivocation, and false absence all quarantine.
17. Migration failure after witness commit leaves the broker stopped and preserves witness history.
18. New-format claims cannot collide with any legacy approval, nonce, or request reservation.
19. Existing legacy job IDs and status/result references remain unchanged.
20. No test uses customer source, permanent keys, live credentials, a real witness, paid infrastructure, host provisioning, or production data.

These tests establish only deterministic model behavior. They do not prove real SQLite host power-loss durability, independent witness operation, cryptographic checkpoint security, provider correctness, or production recovery.

## 15. Explicit non-authorization

This Stage 0 design does not select or provision a witness/provider, rotate keys, alter protocol-v2 signatures, migrate SQLite, change broker runtime, authorize host installation, run a real restore drill, or enable customer-source execution. The current broker remains witness-free and cannot automatically detect a structurally valid stale SQLite backup; Phase 6 remains unaccepted. A later implementation requires separate owner approval, qualified security review, and explicit authorization for credentials, migrations, hosting, and operational cutover.


### Canonical type and source-provenance clarifications

- `trust_epoch` is the positive integer assigned by the authenticated witness enrollment. The manifest must encode it as a JSON integer, never as a free-form string; the illustrative placeholder above is not a literal type example.
- Record the source database identity at capture: canonical resolved database path, filesystem device/inode identity where available, owner and permission identity, SQLite application/schema identifiers, and the broker/approval-key enrollment tuple. Treat this as provenance evidence, not as a freshness secret.
- Bind the exact online-backup snapshot to the manifest using the canonical inventory digest and a separately recorded snapshot-file digest. The snapshot-file digest is diagnostic/provenance evidence; the canonical inventory digest remains the commitment to replay reservations.
- Immediately before any migration/cutover decision, while the broker remains stopped, revalidate the source database identity and independently recapture the supported inventory. Require the same schema version, row counts, canonical inventory digest, and expected source identity. Any replacement, metadata/provenance ambiguity, or inventory change aborts activation. Do not compare only timestamps or file size.
- The original source identity and final revalidation result must be retained in the controlled bootstrap audit record alongside the snapshot reference and checkpoint identity.
