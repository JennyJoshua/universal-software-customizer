# Witness legacy bootstrap — bounded staging and atomic finalization

**Status:** Stage 0 design proposal only; no runtime implementation, provider, migration, or production bootstrap is authorized.
**Parent design:** `docs/monotonic-witness-bootstrap-design.md`.
**Related contracts:** authenticated checkpoints and append-only history; broker identity/trust epoch; claim lookup and orphan recovery.
**Scope:** Resolve R-06 by transferring a frozen legacy replay inventory in bounded, ordered, idempotent chunks without exposing a partial bootstrap as active history.

## 1. Security invariants

1. The broker remains stopped or signed-submission-disabled from inventory capture until independent verification and separately authorized activation.
2. A bootstrap is one logical transaction identified by one immutable `bootstrap_id` and manifest digest.
3. Staging data is not active replay history and cannot produce a `FRESH` broker state or an active checkpoint.
4. Only an atomic finalization after complete validation may publish the bootstrap as finalized history.
5. Exact retries return the original result; conflicting retries never overwrite prior staged or finalized data.
6. Finalized reservations and checkpoints are immutable. There is no reset, truncate, delete, replace, or restart-from-empty recovery path.
7. Lost responses are ambiguous outcomes. Recovery always reuses the same manifest, chunk identity, and finalization identity.

## 2. Canonical manifest

The source inventory must first be frozen from one consistent SQLite snapshot under the parent bootstrap design. The manifest is versioned and includes at least:

- `manifest_version` and canonicalization identifier;
- `bootstrap_id`, `broker_id`, and `trust_epoch`;
- exact source schema version and snapshot identity/digest;
- approval-ID, nonce, request-ID, and legacy-job counts;
- total reservation count and total canonical byte length;
- inventory digest over the complete deterministically ordered reservation stream;
- chunking profile/version and maximum permitted chunk records/bytes;
- approval-key fingerprint and the applicable enrollment/checkpoint identity.

The manifest must bind the full logical inventory, not merely a client-provided count. The witness independently validates the canonical manifest and all uploaded records. The final wire encoding and digest construction remain subject to qualified review; do not invent a cryptographic tree or reuse an unauthenticated digest as proof of freshness.

The inventory retains the original legacy `approval_id → job_id` mapping. Nonce and request reservations remain independent sets; no missing association, payload digest, or timestamp may be manufactured.

## 3. Staged bootstrap state machine

Conceptual witness-side states:

- `ABSENT`: no bootstrap has been initiated for this broker/epoch.
- `STAGING`: one authorized manifest is accepted; zero or more valid chunks have been durably staged.
- `READY_TO_FINALIZE`: every expected chunk is present in exact order and the reconstructed inventory matches all manifest counts and commitments.
- `FINALIZED`: the complete reservation set and bootstrap manifest are atomically committed to immutable witness history and a signed checkpoint.
- `ABORTED_EXPIRED`: an incomplete staging session expired before finalization; it is not active history and cannot be resumed under a different manifest.

A broker observing any state other than a verified `FINALIZED` result remains disabled. The witness must not issue an active freshness checkpoint for `STAGING`, `READY_TO_FINALIZE`, or `ABORTED_EXPIRED`.

Only one bootstrap ID/manifest may be active for a given broker/epoch. A different manifest presented while a session exists is a conflict, not a replacement.

## 4. Logical operations

Names are conceptual and do not select HTTP, RPC, storage, provider, or a wire encoding.

### `begin_bootstrap(manifest)`

- Authenticate and authorize the broker for the exact broker/epoch/key tuple.
- Require the target broker/epoch to have no prior claims, legacy reservations, or finalized bootstrap, except an exact retry of the same manifest.
- Validate manifest version, canonicalization, counts, limits, snapshot metadata, and bootstrap ID derivation.
- Durably create one staging session bound to the manifest digest.
- Return the same staging-session identity on an exact retry; reject any conflicting manifest.
- Do not publish staged rows as active claims or a valid checkpoint.

### `upload_bootstrap_chunk(bootstrap_id, manifest_digest, chunk)`

Each chunk is bound to:
- `chunk_index` (zero-based, contiguous);
- first and last canonical reservation sort keys;
- per-type and total record counts;
- canonical byte length;
- chunk digest and manifest digest;
- the ordered reservation records.

Rules:

- Chunks are bounded by both record count and encoded bytes. The exact maxima must be fixed in a versioned, server-enforced profile before implementation; clients cannot raise them.
- The first accepted chunk has index 0. New chunks must arrive in strictly increasing contiguous index order. A gap, overlap, duplicate identifier, wrong sort boundary, or altered record is rejected.
- An exact retry of an already accepted chunk (same bootstrap, manifest, index, bytes, and digest) returns its original acknowledgement without adding records.
- A retry for the same index with different bytes/digest is a conflict and quarantines the bootstrap.
- A chunk for another manifest, broker, epoch, or expired session is rejected.
- A lost acknowledgement is resolved by retrying the exact chunk; never skip to the next index based on a timeout.
- The witness independently recomputes chunk digest, validates canonical order and uniqueness, and checks that chunk boundaries continue the previous accepted chunk.
- Staging acknowledgements are authenticated but explicitly marked non-final and cannot be interpreted as proof that any reservation is active.

### `finalize_bootstrap(bootstrap_id, manifest_digest)`

Finalization is permitted only when:
- every expected chunk index is present exactly once;
- all chunk record and byte counts match the manifest;
- all reservation types and uniqueness domains validate;
- the concatenated canonical inventory exactly matches the manifest inventory digest and total counts;
- the bootstrap target remains otherwise empty for this broker/epoch; and
- the broker enrollment and checkpoint trust chain remain current.

The witness then atomically:
1. commits the complete legacy reservation set and bootstrap manifest as immutable log events/reservations;
2. binds the final bootstrap digest and reservation count to one authenticated checkpoint;
3. changes the session to `FINALIZED`; and
4. returns the finalized checkpoint and a receipt identifying the exact manifest.

No observer may see a partially finalized set. The finalization transaction must have one durable commit point. A response lost after commit is recovered by retrying the same finalization identity and receiving the same immutable receipt/checkpoint.

An exact finalization retry after success returns the original finalized result. A different manifest, missing chunk, altered chunk, or conflicting finalization request fails closed. A finalized bootstrap can never be reopened or overwritten.

### `read_bootstrap_status(bootstrap_id)`

An authenticated, read-only status operation may return the state, accepted chunk count, next expected index, manifest digest, and finalized receipt/checkpoint if present. It must not mutate state or reveal another broker's staging details. Status alone does not activate the broker; the broker must read back and independently verify the complete finalized history and compare it with the frozen local snapshot.

## 5. Staging expiry and cleanup

Incomplete staging data may consume bounded temporary storage only. The witness must enforce a configured staging lifetime and per-broker/global staging quotas.

- Expiry applies only before finalization.
- An expired staging session becomes `ABORTED_EXPIRED`; it cannot be silently resumed, edited, or replaced while its broker/epoch state is ambiguous.
- Cleanup may remove temporary chunk bytes only after an authenticated, auditable expiry decision and only if no finalization commit occurred.
- Cleanup must retain a minimal authenticated tombstone of the bootstrap ID, manifest digest, expiry reason/time, and finalization status so a delayed client cannot mistake the expired session for an unused witness.
- Cleanup must never delete finalized reservations, final checkpoints, claim history, or trust-transition events.
- If the witness cannot prove whether finalization committed, it must retain/reconcile the state and fail closed; it must not clean up as though the session were merely incomplete.

A new bootstrap attempt after expiry requires a separately governed decision and a new frozen inventory review. It is not an ordinary retry and must not coexist with uncertain prior finalized history.

## 6. Broker-side sequence and activation gate

1. Stop the broker and disable signed submissions.
2. Create and verify one consistent SQLite snapshot; compute the canonical manifest from that snapshot only.
3. Authenticate to the witness and begin the exact manifest.
4. Upload each bounded chunk in canonical order, resolving every lost response with an exact retry or authenticated status read.
5. Finalize using the exact bootstrap ID and manifest digest.
6. Read back the entire finalized reservation history through the signed checkpoint, including required inclusion, consistency, pagination, and completeness proofs.
7. Compare exact reservation sets, mappings, counts, and digest with the frozen SQLite snapshot.
8. Revalidate the source database/snapshot identity and confirm no source change invalidated the capture.
9. Persist checkpoint/bootstrap references only through a separately reviewed and explicitly approved schema migration.
10. Keep the broker disabled until independent review and explicit owner authorization approve activation.

A successful witness finalization alone is not permission to activate. Any incomplete upload, timeout with unresolved state, changed snapshot, missing/duplicate reservation, invalid proof, or local persistence uncertainty leaves the broker disabled.

## 7. Failure matrix

| Failure | Required behavior |
|---|---|
| Begin response lost | Read status or retry exact manifest; never create a second bootstrap ID |
| Chunk acknowledgement lost | Retry exact same chunk; do not advance index until confirmed |
| Duplicate exact chunk | Return original acknowledgement; no duplicate reservations |
| Same index, different chunk bytes | Conflict; quarantine; do not overwrite |
| Missing or out-of-order chunk | Reject finalization; remain staging/disabled |
| Chunk from another manifest/broker/epoch | Reject and audit |
| Total count/length/digest mismatch | Reject finalization; preserve evidence; no active checkpoint |
| Witness restarts during staging | Recover the same durable staging state or fail closed; never infer empty |
| Finalization commits, response lost | Exact finalization retry returns the same finalized receipt/checkpoint |
| Finalization outcome cannot be determined | Keep broker disabled; reconcile authenticated status/history |
| Source SQLite changes after snapshot | Abort activation; recapture only while disabled and under a new governed attempt |
| Cleanup races with finalization | Serialize the decision; finalized state always wins and cannot be cleaned |
| Unexpected pre-existing witness history | Reject bootstrap; never reset or overwrite |
| Local migration/persistence fails after finalization | Keep broker disabled; preserve finalized witness history and reconcile locally |

## 8. Required synthetic acceptance tests

1. Begin accepts one valid manifest and exact retry returns the same staging identity.
2. A conflicting manifest for the same broker/epoch is rejected.
3. Valid ordered chunks reach `READY_TO_FINALIZE` but remain invisible as active reservations.
4. Exact duplicate chunk retry is idempotent; altered same-index retry conflicts.
5. Missing, skipped, reordered, overlapping, oversized, malformed, cross-manifest, and duplicate-identifier chunks are rejected.
6. Per-chunk count/length/digest and total manifest count/length/digest are independently recomputed.
7. Finalization is impossible until all chunks and commitments validate.
8. Finalization atomically publishes every reservation and one checkpoint; no partial visibility is possible.
9. Lost begin, chunk, and finalize responses recover using the same identifiers and never duplicate state.
10. Expired staging cleanup removes only temporary bytes and retains an authenticated tombstone.
11. Cleanup/finalize concurrency cannot delete or partially publish a finalized bootstrap.
12. Unexpected prior history, witness outage, malformed checkpoint, or uncertain finalization leaves the broker disabled.
13. Source snapshot mutation, unsupported schema, incomplete inventory, or digest mismatch prevents activation.
14. Finalized reservations remain immutable and survive simulated restart/restore.
15. No test uses production data, customer source, real credentials, permanent keys, paid infrastructure, or a production witness.

All tests are deterministic fixture-level evidence only. They do not prove real storage atomicity, provider durability, cryptographic correctness, independent administration, or host-level power-loss behavior.

## 9. Open implementation gates

Before implementation, the owner and qualified reviewers must decide:
- exact canonical manifest/chunk encoding and digest/tree construction;
- server-enforced maximum chunk records, bytes, staging duration, and quota values;
- transaction isolation and durable atomic finalization semantics of the selected store;
- authenticated staging status and receipt formats;
- retention and privacy of temporary chunks and expiry tombstones;
- how a new bootstrap attempt is governed after an expired or ambiguous prior session;
- the exact SQLite snapshot identity and source-change detection procedure (R-09);
- independent monitoring, backup/restore, and incident response.

No numeric limits are invented in this design. They must be measured against the actual frozen inventory, transport constraints, witness store, and recovery objectives before implementation.

## 11. Canonical chunk framing

To make chunk boundaries, byte lengths, and retries deterministic, the canonical reservation stream uses this fixed type order:

1. approval reservations, sorted by the UTF-8 bytes of `approval_id` (then `legacy_job_id`);
2. nonce reservations, sorted by the UTF-8 bytes of the nonce;
3. request reservations, sorted by the UTF-8 bytes of the request ID.

Each stream item is a typed canonical JSON record. Frame each record as an unsigned 64-bit big-endian byte length followed by the exact UTF-8 canonical record bytes. The complete inventory stream is the concatenation of those framed records. `total_canonical_byte_length` is the exact byte length of that stream, including the eight-byte frame prefix for every record and excluding the manifest and transport envelopes. A chunk's `canonical_byte_length` is calculated by the same rule over the records in that chunk; the sum of chunk byte lengths must equal the manifest total.

The manifest's `expected_chunk_count` is the number of chunks produced under the named versioned chunking profile. An empty inventory has zero chunks and zero canonical reservation byte length, but still requires begin and atomic finalization of its empty manifest marker.

The chunk digest is SHA-256 over the ASCII domain label `usc-legacy-chunk-v1`, one NUL byte, and the canonical UTF-8 chunk envelope excluding the `chunk_digest` field itself. That envelope binds the bootstrap ID, manifest digest, chunk index, first/last typed sort keys, per-type and total counts, canonical byte length, and framed reservation records. The witness recomputes the digest from received bytes. The inventory digest remains independently calculated from the complete canonical manifest as defined by the parent bootstrap design; neither digest is a checkpoint signature or a substitute for authenticated inclusion/consistency proofs.

Chunk partitioning is deterministic for a given inventory and chunking-profile version. The profile defines server-enforced maximum records and bytes and the partitioning rule; numeric limits remain intentionally unset until measured and approved. The witness rejects a client that changes the profile, chunk count, partition boundaries, or record ordering mid-session.

## 12. Explicit non-authorization

This proposal does not select a witness provider, storage engine, API transport, cryptographic library, chunk size, staging duration, or quota; create credentials or keys; alter protocol v2; migrate SQLite; modify broker runtime; provision a host; run a real bootstrap; or enable customer-source processing.

The current broker remains witness-free. A staged or partially uploaded inventory is never fresh or active. Only a separately reviewed implementation, complete verification, and explicit owner-authorized activation could change that posture.
