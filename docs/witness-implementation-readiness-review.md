# Monotonic witness — implementation-readiness review

**Status:** Internal architecture review; no runtime integration or implementation authorization.
**Reviewed baseline:** `9996987c4bc6a361de977ad496b46b7340ef66ea` (main, 3 December 2026).
**Scope:** Witness protocol contract, legacy replay-ledger bootstrap, retention/restore design, production broker and SQLite state implementation, and synthetic witness model.
**Execution boundary:** Documentation and synthetic-only tests. No provider selection, credentials, migration, host provisioning, key rotation, production recovery, customer-source processing, or pilot is authorized.

## 1. Executive assessment

**Decision: NOT READY for witness runtime integration.** The direction is sound: an independently administered monotonic witness can close the stale-SQLite-backup gap, and the legacy bootstrap design correctly refuses to invent associations that the existing schema never stored. The current repository has useful deterministic fake-witness and SQLite model tests, but these are not a production protocol or proof of authenticated witness behavior.

The next safe step is to close the protocol and bootstrap design gaps, then strengthen the synthetic model. Do not connect a real witness or modify the broker's production runtime until the design gates in this review are resolved and separately authorized.

## 2. Code and schema facts confirmed

The current `RunnerStateStore` schema is SQLite `user_version=2` and contains:

- `jobs(job_id, owner_uid, state, profile_id, source_snapshot_sha256, approval_id, release_authorized)`, with unique `job_id` and `approval_id`;
- `seen_requests(request_id)`, with a primary-key uniqueness constraint;
- `seen_nonces(nonce)`, with a primary-key uniqueness constraint.

The broker currently creates a random UUID job ID, then writes the job, request ID, and nonce in one local SQLite transaction. Approval uniqueness is enforced by the jobs table. It has no broker identity, trust-epoch state, witness client, witness checkpoint reference, witness reconciliation state, or durable representation for a consumed witness claim that has no corresponding job.

Protocol v2 provides a canonical signed approval payload. Its `request_id` is an envelope field and is not signed. The approval includes `key_id`, a fingerprint of the configured public-key PEM bytes, but no explicit `trust_epoch`. The current broker verifies the approval and local peer identity before its SQLite transaction.

The existing schema does not link request IDs or nonce rows to individual jobs. It also does not persist the complete canonical signed payload or its digest. Request IDs include state-changing cancel requests as well as signed submissions. These facts support the separate legacy-reservation bootstrap model; they prevent reconstructing historical full-format claim records without fabricating information.

## 3. Findings and required resolutions

### R-01 — Runtime has no stable broker identity or trust-epoch binding
**Severity: Blocking design prerequisite.**

The protocol requires `broker_id` and `trust_epoch`, but neither is currently configured or persisted by the broker. The current approval payload carries `key_id`, not an epoch. A free-form epoch value that can be changed independently of the trusted key would allow configuration ambiguity and could undermine old-approval invalidation.

**Required resolution:** Define a stable broker identity lifecycle and an authenticated mapping from exactly one active approval-key fingerprint to one trust epoch. For the existing protocol version, the conservative compatibility rule is one distinct approval key per epoch, with the witness independently authorized for the exact broker/key/epoch tuple. Rotation must activate a new key and epoch together and reject the old key; do not silently reuse a key across epochs. If the signed payload itself is to carry an epoch, that is a protocol-version change and requires separate review.

### R-02 — Witness authentication and checkpoint cryptography are unspecified
**Severity: Blocking design prerequisite.**

The fake witness uses a test token and returns a plain SHA-256 history digest. That digest detects accidental record mutation in the test fixture; it is not an authenticated checkpoint and cannot prevent a malicious witness administrator from rewriting history and recomputing the digest.

**Required resolution:** Specify separate broker-to-witness authentication and witness-to-broker response authentication. Define checkpoint signing keys, pinned trust roots, key rotation/revocation, broker credential storage and recovery, canonical signed checkpoint fields, and the exact integrity/consistency proof for paginated history. Do not reuse the approval-signing private key as the witness checkpoint key. The checkpoint must bind version, broker, epoch, sequence, record count, history commitment, and bootstrap manifest identity where applicable. A timestamp must remain audit-only.

### R-03 — The fake witness does not enforce the contract's deterministic identities
**Severity: High test gap.**

The test module has helper functions for deterministic `job_id` and `claim_id` derivation, but `FakeWitness.claim_consumption` accepts caller-provided identifiers as opaque strings. It does not independently recompute those IDs or validate that `payload_digest` matches canonical protocol-v2 payload bytes. The test that exercises deterministic helpers proves repeatability of the helper, not witness-side enforcement.

**Required resolution:** Add tests in which the fake witness independently recomputes both domain-separated identifiers and rejects incorrect IDs, non-canonical values, changed payload bindings, and wrong broker/epoch inputs. Add a test that derives the digest from the same canonical payload function used by the approval verifier. Keep this explicitly synthetic: it still will not prove a real witness implementation is correct.

### R-04 — Local schema cannot represent a consumed claim without a job
**Severity: Blocking runtime/schema prerequisite.**

The required ordering is witness claim first, SQLite persistence second. If the witness commits and the local transaction fails, the approval is consumed even though no job exists. The current schema has no independent consumed-claim/tombstone table or witness-reference field; its approval tombstone is the job row itself. The current test-local model has a separate `consumed` table, but the production schema does not.

**Required resolution:** Design a versioned schema that separates replay/consumption records from job metadata. It must preserve legacy approval, nonce, and request reservations; record new-format claim identity, payload digest, epoch, witness sequence/checkpoint reference; and allow a consumed claim to exist without inventing a job. Define how the broker remains quarantined until an orphaned claim is reconciled and durably represented. No migration is authorized by this review.

### R-05 — Exact retry recovery needs an explicit lookup contract
**Severity: High protocol gap.**

Because `request_id` is not signed, a client may resubmit the same signed approval with a different request ID after losing its original request envelope. The contract correctly says this must not create a second job, but the conceptual API does not define a precise lookup operation to recover the existing claim by signed approval identity.

**Required resolution:** Add an authenticated, read-only lookup by broker, epoch, approval ID and nonce (and verify the exact payload digest). It must return either exactly one immutable prior claim, no claim, or a conflict/ambiguous result. It must never create or mutate a claim. If multiple records or a digest mismatch are found, quarantine. Define whether recovery may expose the original job ID to the same authorized requester and how ownership is checked locally.

### R-06 — Legacy bootstrap needs bounded transfer without partial activation
**Severity: High design gap.**

The bootstrap design requires the complete legacy inventory to be appended atomically. The current ledger can contain up to 1,000 job/approval records and 10,000 request IDs, plus nonce records. Sending the entire inventory as one API request may exceed realistic request-size, timeout, or transaction limits. Simply splitting it into independently visible writes would create partial history and violate the contract.

**Required resolution:** Specify a staged bootstrap transaction: begin with a manifest and expected counts/digest; upload bounded, ordered, idempotent chunks; validate per-chunk and total commitments; then atomically finalize one complete bootstrap checkpoint. Until finalization, the bootstrap is not a valid active history and the broker remains disabled. Exact retries must return the same chunk/finalization result; conflicting retries, missing chunks, expired staging sessions, or unexpected prior history must fail closed. Define safe cleanup of incomplete staging data without permitting deletion of finalized history.

### R-07 — Full-history reconciliation needs a scale and proof strategy
**Severity: High design gap.**

The current synthetic model retrieves the complete witness history and validates a whole-history digest. This is a good small-fixture model, but indefinite replay retention makes full-history transfer and hashing increasingly expensive. A plain digest also does not supply an efficient proof that an older local checkpoint is a prefix of the current witness history.

**Required resolution:** Define a versioned append-only commitment and consistency-proof approach (for example, a reviewed Merkle-log construction) that supports: (a) initial full reconciliation/bootstrap; (b) proving a previously stored authenticated local checkpoint is a prefix of the current witness head; and (c) retrieving every later record in bounded pages. Bind each page to one authenticated checkpoint and verify continuity, inclusion, and consistency. Do not implement a custom cryptographic construction without qualified review. If full history remains the chosen initial approach, document measured size/time limits and an explicit scale ceiling.

### R-08 — Retention, capacity and recovery ownership remain unresolved
**Severity: High operational decision.**

The current safe behavior is indefinite replay retention and fail-closed capacity. The witness design also requires immutable claims for the entire trust-epoch lifetime. The design resolution is now specified in `docs/witness-retention-capacity-and-recovery-governance.md`: separate immutable replay/history retention from job/artifact lifecycle; define independent capacity domains and pre-commit admission control; reserve bounded diagnostic capacity; require independent checkpoint monitoring; treat witness restore as untrusted until reconciled to a separately retained monotonic head; minimize and protect linkable identifiers; separate operator, trust, monitoring and recovery roles; and require multi-person recovery authorization.

**Resolution status:** Design coverage is documented, but R-08 is not considered closed for implementation or production. Numeric quotas, warning/hard thresholds, retention/disposition periods, backup cadence, RPO/RTO, provider/IAM separation, monitoring independence, incident roles and recovery quorum remain explicit owner and qualified-review decisions. No auto-expiry, pruning, reset or delete operation is acceptable as a capacity workaround. Epoch retirement and any future data disposition require separate governance and security review.

### R-09 — Legacy bootstrap requires an explicit inventory consistency proof
**Severity: High implementation prerequisite.**

The bootstrap document correctly requires the broker to be stopped and the inventory to be frozen. However, a database backup plus a later inventory read must be demonstrably the same snapshot; filesystem copying or independent table reads could produce a mixed inventory if a writer or administrator changes the database.

**Required resolution:** Specify one consistent SQLite snapshot/backup identity and compute all inventory rows and counts from that exact snapshot. Verify schema version and integrity on the snapshot; hash the canonical sorted inventory; record the source database identity and snapshot digest; and ensure the source has not changed before activation. A mismatch or unsupported schema leaves the broker disabled. The inventory must include all rows in each uniqueness domain and retain the legacy approval-ID-to-job-ID mapping without manufacturing nonce/request associations.

## 4. Synthetic test additions required before runtime work

Extend the existing test-local model to cover:

1. Fake-witness independent recomputation of deterministic job and claim IDs.
2. Payload digest derived from canonical protocol-v2 bytes, including rejection of mismatched digest.
3. Exact retry after simulated client restart with original request ID; changed request ID lookup by approval ID/nonce and digest.
4. Read-only lookup outcomes: absent, exactly one match, conflicting match, wrong epoch, wrong digest.
5. A production-schema-shaped model with independent consumed-claim rows and jobs, including consumed-without-job quarantine.
6. Bootstrap manifest, bounded chunk upload, duplicate chunk retry, missing/reordered/altered chunk rejection, finalization, response loss, and no visibility before finalization.
7. Inventory snapshot consistency and unsupported schema / incomplete inventory failure.
8. Signed checkpoint envelope verification using a test-only key, including wrong signer, altered fields, stale checkpoint, and key rotation/revocation cases. Clearly label this as fixture-level signature testing, not independent key governance.
9. Checkpoint consistency proofs and bounded page continuity across a growing witness head.
10. Concurrency races for each uniqueness domain (approval ID, nonce, request ID), not only one shared-approval race.

Do not use customer source, real credentials, permanent keys, paid infrastructure, or production data in these tests.

## 5. Recommended staged implementation plan

### Stage 0 — Close the design contract (current stage)
- Resolve R-01 through R-09 in documentation.
- Publish a single versioned wire-format and state-machine specification.
- Define all error/outcome codes and retry/lookup semantics.
- Record explicit owner decisions separately from technical recommendations.
- Obtain qualified review of checkpoint cryptography and trust/epoch governance before choosing a real provider or protocol.

### Stage 1 — Strengthen the synthetic model
- Implement the test additions in Section 4.
- Keep the fake witness and SQLite model test-local.
- Ensure every new failure mode results in a fail-closed state.
- Run the full CI suite and retain exact commit/run evidence.

### Stage 2 — Independent design/security review and owner gates
- Review the complete protocol, bootstrap process, migration design, key lifecycle, and recovery model with a qualified independent reviewer.
- Obtain explicit owner approval for witness provider/administration, permanent credentials, trust-epoch/key governance, and any hosted or paid dependency.
- Obtain separate explicit approval before a database migration, host provisioning, or real restore drill.

### Stage 3 — Runtime integration proposal (not authorized yet)
Only after Stages 0–2 are complete: prepare a narrowly scoped implementation PR series for the witness client, durable consumption schema, startup state machine, bootstrap tooling, and recovery controls. Keep broker submissions disabled by default and retain synthetic-only inputs. No customer-source execution or release capability is implied.

## 6. Explicit non-authorization and current posture

This review does not select a provider, create credentials, change protocol v2, modify the broker or SQLite schema, run a migration, rotate keys, provision a host, execute a real restore, enable customer-source handling, or accept Phase 6.

The current broker remains witness-free. A structurally valid stale SQLite backup cannot currently be detected automatically. If a restore is suspected or database provenance is uncertain, signed submissions must remain disabled pending controlled recovery.

**Readiness outcome:** design direction accepted for further specification; runtime integration remains blocked pending R-01 through R-09, synthetic model strengthening, qualified independent review, and the separate owner approvals described above.


## 7. Retention, capacity and recovery governance companion

`docs/witness-retention-capacity-and-recovery-governance.md` provides the detailed R-08 design resolution and synthetic acceptance criteria. It is a design proposal only. It does not make the outstanding owner/security decisions or authorize runtime work.
