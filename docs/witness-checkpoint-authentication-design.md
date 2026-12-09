# Witness checkpoint authentication and append-only history design

**Status:** Stage 0 design proposal only; no cryptographic protocol or provider is approved.
**Reviewed baseline:** `52485133a6dd6e0e57205454e5c0206e1110948a`.
**Related designs:** witness protocol contract; broker identity and trust-epoch design.
**Non-authorization:** No signing key, broker credential, witness service, provider, cryptographic library, migration, host, or runtime integration is created or selected.

## 1. Security decision

A checkpoint must be both **authenticated** and **verifiably consistent with append-only history**. A plain hash is not authentication. A digital signature authenticates the checkpoint signer, but does not by itself prove that the signer has not signed two conflicting histories or that the signing key remains trustworthy.

The design direction is:

1. Use a versioned, canonical checkpoint envelope signed by a dedicated witness checkpoint-signing identity.
2. Commit the ordered immutable claim and lifecycle-event history using a reviewed append-only Merkle log construction, compatible with an established transparency-log specification (RFC 6962-style tree hashing is a candidate).
3. Require inclusion proofs for returned records, consistency proofs between previously trusted and current tree heads, and strict sequence/page continuity.
4. Pin the checkpoint trust root during separately governed witness enrollment; authenticate the broker to the witness independently of approval signing.
5. Add independent checkpoint monitoring/cosigning or equivalent externally retained checkpoints to detect witness equivocation. A witness that can rewrite its log and freely replace its signing key defeats a single-signer design.
6. Fail closed on every unverifiable, stale, conflicting, incomplete, or ambiguous response.

This is a design direction only. A qualified reviewer must select and validate the exact standard, library, signature scheme, key custody and anti-equivocation deployment before implementation.

## 2. Separate trust roles

Keep these roles and keys distinct:

| Role/material | Function | Separation requirement |
|---|---|---|
| Approval signing key | Signs the protocol-v2 approval payload | Never used for broker authentication or witness checkpoints |
| Broker authentication credential | Authenticates one enrolled broker to the witness | Never used as an approval or checkpoint signing key |
| Witness checkpoint signing key | Signs checkpoint envelopes and authenticated transition statements | Separate from approval key, broker credential, and ordinary service-admin credentials |
| Witness trust root | Authorizes checkpoint-signing key enrollment/rotation | Pinned independently by the broker; private root material kept offline or equivalently protected |
| Independent monitor/cosigner identity | Retains/validates observed checkpoints and detects conflicting heads | Must not be controlled by the same administrative and credential domain as the witness signer |

TLS protects transport and can authenticate the broker, but transport authentication alone is insufficient: checkpoints must remain independently verifiable after being stored locally or exported for audit.

## 3. Canonical checkpoint envelope

The versioned signed envelope must bind, at minimum:

- `checkpoint_version` and canonicalization identifier;
- immutable `witness_id`;
- `broker_id` and `trust_epoch`;
- `tree_algorithm` and hash algorithm identifiers;
- `tree_size` (number of committed log leaves);
- `root_hash` (commitment to the exact ordered history);
- `last_sequence` and a defined relationship between claim/event sequence and tree position;
- `record_count_by_type` or a separately authenticated manifest if non-claim lifecycle events share the log;
- `bootstrap_manifest_digest` when the log includes a legacy bootstrap;
- `checkpoint_key_id`;
- `issued_at` for audit only;
- signature algorithm identifier and signature.

Canonical serialization must be versioned, deterministic, UTF-8, reject duplicate JSON keys and non-finite values, and use explicit domain separation for checkpoint signatures. The signature must cover every security-relevant field except the signature value itself. Unknown versions, algorithms, fields, or canonicalization rules are rejected.

The exact wire encoding, signature algorithm, key size, and canonicalization library remain open pending qualified cryptographic review. Do not invent a custom signature or tree construction.

### Claim and lifecycle log leaves

Every accepted claim and every trust-relevant lifecycle event (enrollment, epoch activation, key rotation, suspension, revocation, recovery, retirement, bootstrap finalization) must have an immutable, typed, versioned leaf. A leaf binds the event type, broker ID, epoch, event identifier, canonical payload digest, and required references. Do not place private keys, raw credentials, full source content, or unnecessary personal information in the log.

The tree position and claim sequence are separate concepts unless the final wire contract explicitly defines a one-to-one mapping. If events and claims share a tree, the checkpoint must bind both tree size and the last claim sequence so pagination cannot confuse event offsets with claim sequence numbers.

## 4. Authentication and trust-root lifecycle

### Broker-to-witness request authentication

- Authenticate each broker using a separately governed proof-of-possession credential bound to its registered `broker_id`.
- Authorize every request against the current witness enrollment tuple `(broker_id, trust_epoch, approval_key_fingerprint)`.
- Bind request method/operation, broker, epoch, request nonce or idempotency identity, and request-body digest to the authenticated channel/request.
- Reject replayed administrative or state-changing requests; read-only checkpoint/history queries must still be authenticated and rate/size bounded.
- TLS/mTLS is a candidate transport, not a selected provider or complete protocol. Exact credential format and recovery remain open.

### Checkpoint key enrollment and rotation

- Pin a witness trust root during an independently approved enrollment ceremony. Do not trust a root first received from the same unauthenticated response it is meant to authenticate.
- The root authorizes a checkpoint-signing key ID, public-key fingerprint, algorithm, validity/status, and activation/retirement sequence.
- A checkpoint key rotation must be authorized by the pinned root (and, where feasible, the previous active checkpoint key), include the last checkpoint signed by the old key and the first checkpoint signed by the new key, and be recorded as an immutable log event.
- Revocation, emergency disablement, and root replacement require separately authorized, auditable transitions. Old keys remain identifiable for verification of historical checkpoints but cannot sign new active checkpoints after retirement.
- If the root, key status, rotation chain, or revocation state cannot be verified, the broker remains quarantined.

A checkpoint signature authenticates what a key signed. It does not prove the private key was never compromised, that the signer was honest, or that an administrator did not obtain signing authority.

## 5. Append-only commitment and consistency

Use a reviewed, established append-only Merkle transparency-log construction and a maintained implementation. RFC 6962-style domain-separated leaf/node hashing is a candidate baseline; exact version and compatibility must be selected by qualified review. Do not implement custom Merkle proofs or alter tree rules ad hoc.

Required proof properties:

1. **Inclusion:** Each returned leaf is proven to belong to the exact signed checkpoint root and tree size.
2. **Consistency:** A previously trusted tree head is proven to be a prefix of the newer tree head; tree size cannot decrease and a different root at the same size is a conflict.
3. **Completeness for reconciliation:** The broker obtains every required record in the sequence range, not merely a valid inclusion proof for a selected subset.
4. **Page continuity:** Pages are bounded and bound to one checkpoint digest/tree size. Page offsets and sequence ranges must be contiguous, non-overlapping, and complete through the checkpoint.
5. **Stable snapshot:** All pages in one reconciliation are served against the same immutable checkpoint. If the witness head advances, the client completes against the pinned checkpoint or restarts with a newly verified checkpoint and consistency proof.
6. **Epoch separation:** Every leaf and checkpoint is scoped to the registered broker and epoch. Cross-broker or cross-epoch proofs are rejected.

For each page, require the checkpoint digest, page index/offset, first and last sequence, record count, ordered records, and the required inclusion/range proofs. Validate exact page ordering and total expected count; a high-watermark, page count, or hash of a client-selected subset is not enough.

For incremental reconciliation, first verify a consistency proof from the last locally persisted authenticated checkpoint to the new checkpoint, then retrieve every intervening record in bounded pages. If no previously trusted checkpoint exists, perform full-history reconciliation/bootstrap. A restored local database cannot establish freshness merely by presenting its own checkpoint; it must match an authenticated witness checkpoint and complete proof.

## 6. Equivocation and independent observation

A single witness signature plus Merkle consistency proofs does not fully protect against a witness that controls its signing key and presents different signed heads to different clients, especially when a client has lost its last trusted checkpoint.

At least one independently administered anti-equivocation mechanism is required before relying on the witness for rollback resistance. Candidate designs:

- **Independent monitor:** A separate administrative domain continuously obtains signed checkpoints, verifies consistency, stores the latest tree head durably, and alerts on conflicting or regressing heads.
- **Cosigning quorum:** Checkpoints require signatures from a defined quorum of independently controlled checkpoint authorities before brokers accept them.
- **External checkpoint anchoring:** Periodically publish a signed checkpoint digest to an independently controlled append-only system whose history the witness cannot rewrite.

The final design must specify who operates the monitor/cosigners, how independence is demonstrated, quorum/liveness trade-offs, alert and incident response, and how brokers verify the required evidence. Merely running another process/container/account under the same host or administrator is not independence.

If the anti-equivocation service is unavailable, has a conflicting head, or cannot prove continuity from the broker's trusted state, signed submissions remain disabled. The owner and independent reviewer must choose the minimum acceptable arrangement; this document does not choose a vendor or service.

## 7. Reconciliation protocol outcomes

The checkpoint/history client must return typed outcomes rather than a boolean:

- `VERIFIED_CURRENT`: checkpoint signature, trust chain, consistency, pages, inclusion and completeness all verify.
- `STALE_CHECKPOINT`: witness response is older than a trusted checkpoint or has a regressing tree size/sequence.
- `EQUIVOCATION`: conflicting roots/signatures for the same witness/tree size or incompatible history.
- `INCOMPLETE_HISTORY`: missing, duplicated, reordered, overlapping, truncated, or unprovable records/pages.
- `UNAUTHORIZED`: broker, epoch, credential, or key binding is not authorized.
- `UNTRUSTED_SIGNER`: checkpoint key is unknown, revoked, expired, or has an invalid transition chain.
- `UNAVAILABLE_OR_UNKNOWN`: timeout or transport failure leaves the result uncertain.
- `MALFORMED`: unsupported schema, algorithm, encoding, field, or invalid proof.

Only `VERIFIED_CURRENT` may contribute to a later full broker reconciliation decision. None of these outcomes alone marks the local database fresh; the broker must also reconcile the witness records against its local durable consumed-claim state.

## 8. Required synthetic tests

Extend the fake-witness model before runtime integration:

1. Canonical checkpoint signature verifies and binds every required field.
2. Mutation of each signed field, signature, algorithm, key ID, broker, epoch, tree size, root, or bootstrap digest is rejected.
3. Unknown, revoked, expired, or incorrectly rotated checkpoint keys are rejected.
4. Checkpoint signed by a wrong root/key or from another witness is rejected.
5. Same tree size with different roots is classified as equivocation.
6. Smaller tree size, sequence regression, or old checkpoint is rejected.
7. Valid inclusion proofs pass; altered, missing, duplicated, reordered, or cross-checkpoint proofs fail.
8. Valid consistency proof from a pinned prior head passes; invalid proof or non-prefix tree fails.
9. Page gaps, overlaps, duplicates, reordering, wrong page index, wrong checkpoint digest, and head movement fail closed.
10. Full initial history and incremental history both require complete record coverage.
11. Witness-signed conflicting heads observed by an independent test monitor are detected.
12. Monitor/cosigner outage or missing evidence keeps the broker quarantined.
13. Key rotation verifies the old/new transition chain and rejects post-cutover signatures by the retired key.
14. No test treats a timestamp, TLS connection, high-watermark, or unsigned SHA-256 digest as proof of freshness.
15. No test uses customer data, permanent keys, live credentials, paid infrastructure, or a production witness.

Test-only signing keys and deterministic fixtures prove code-path behavior only; they do not prove real-world key custody, witness independence, or anti-equivocation operations.

## 9. Open decisions and review gates

- Exact transparency-log standard/version and maintained library.
- Checkpoint signature algorithm, canonical envelope format, trust-root and signing-key custody.
- Broker authentication credential type, TLS/mTLS profile, replay defense and recovery.
- Independent monitor, cosigning quorum, or external anchor; who administers it and how independence is established.
- Retention, privacy, audit access, alerting, availability, incident response and recovery.
- Whether claims and governance events share one tree or use linked commitments.
- Maximum page size, proof size, checkpoint frequency, and capacity/latency objectives.

A qualified cryptographic reviewer must assess the chosen Merkle-log implementation, canonicalization, signature verification, key rotation, proof completeness, and equivocation model before runtime implementation.

## 10. Explicit non-authorization

This proposal does not select a cryptographic algorithm or library, provider, host, service, or independent monitor; create credentials or keys; modify protocol v2; implement a witness; alter the broker or SQLite schema; run migrations; provision infrastructure; or authorize customer-source processing, pilot, release, or production deployment.

The current broker remains witness-free. If checkpoint authentication, trust-chain validation, consistency, completeness, or anti-equivocation cannot be established, the future broker must remain quarantined and signed submissions disabled.
