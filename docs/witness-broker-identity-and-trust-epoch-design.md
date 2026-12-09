# Witness broker identity and trust-epoch design

**Status:** Stage 0 design proposal only; not approved for runtime implementation.
**Parent documents:** `docs/monotonic-witness-protocol-contract.md`, `docs/approval-authority-governance-proposal.md`.
**Reviewed baseline:** ` 28ff01583adf55a6e239ce5a159a761b13486565 `.
**Scope:** Stable broker identity, approval-key identity, trust-epoch assignment, rotation, revocation, clone/restore handling, and fail-closed lifecycle.
**Non-authorization:** No identity is provisioned, no key is generated or rotated, no witness is selected, no credential is created, and no broker/database/runtime configuration is changed.

## 1. Decision summary

Adopt the following design direction for further review:

1. Each independently operated broker installation has one immutable, opaque `broker_id`.
2. Each broker has exactly one active approval-key fingerprint per active trust epoch.
3. The independent witness is the authority that registers and advances the broker's epoch. The broker cannot select, increment, reset, or restore an epoch by editing local configuration.
4. A trust-epoch transition and approval-key activation are one atomic governance event. The witness binds the new epoch to the exact new public-key fingerprint and broker identity.
5. Protocol v2 remains unchanged for compatibility: its signed payload binds `key_id`, but not `trust_epoch`. Therefore the witness's authenticated broker credential and enrollment record must bind the tuple `(broker_id, trust_epoch, key_fingerprint)`. A future signed-payload epoch field requires a new protocol version and separate review.
6. No overlapping old/new approval keys are accepted for new submissions during rotation. The cutover is fail-closed and has an explicit recovery path.
7. Restoring, cloning, or copying broker files does not create a new identity or authorize an old epoch. A copied installation must be quarantined until independently enrolled and reconciled.

This is a recommended architecture, not a final owner/governance decision.

## 2. Identity definitions

### 2.1 broker_id

- Opaque, globally unique identifier generated during a separately governed enrollment ceremony; UUIDv4 is acceptable as an identifier format, but randomness alone is not proof of identity.
- Immutable for the lifetime of one broker installation and never derived from hostname, IP address, filesystem path, OS UID, database contents, or approval key.
- Bound by the witness to one independently authenticated broker credential or equivalent proof-of-possession mechanism.
- Must not be shared by two concurrently active broker installations.
- A rebuilt host may retain the same identity only through an explicit recovery/re-enrollment ceremony proving continuity and revoking or disabling the prior instance credential.
- A clone, image, copied database, or restored filesystem must not automatically inherit active authority. If identity continuity cannot be proved, create a new broker identity and treat the old ledger as historical state requiring separately reviewed bootstrap; do not silently start fresh.

The identifier is an identity label, not a secret. Authentication must rely on a separate credential/proof of possession whose storage and recovery are independently governed.

### 2.2 Approval-key fingerprint

The current verifier calculates `key_id` as SHA-256 over the exact configured public-key PEM bytes. The witness enrollment record must use that exact current definition for protocol-v2 compatibility, including PEM formatting. A later move to a canonical DER/SPKI fingerprint is a format change and must be versioned; it must not silently reinterpret existing `key_id` values.

The public-key fingerprint identifies the approval verification key. It is not the broker identity, witness authentication credential, witness checkpoint signing key, or evidence of human approval.

### 2.3 trust_epoch

- Monotonically increasing, witness-assigned positive integer scoped to one `broker_id`.
- Never supplied as an authoritative value by an untrusted submit request.
- Never decremented, reused, reset, or restored from broker SQLite.
- Bound to exactly one approval-key fingerprint and one policy/configuration generation for the active epoch.
- A retired epoch is permanently closed to new claims. Reopening it is forbidden.
- The witness retains the mapping and epoch transition audit for the required governance retention period; consumed claims remain immutable for the full epoch lifetime.

Epoch numbers are sequencing labels, not secrets. Their security comes from authenticated witness state and authorization policy.

## 3. Enrollment record and authorization binding

The witness's authoritative registration for one broker must include:

- registration schema version;
- `broker_id`;
- current `trust_epoch`;
- exact protocol-v2 approval `key_id` / PEM-byte fingerprint;
- broker authentication credential identifier and proof-of-possession method (never the credential secret itself);
- permitted broker status (`PENDING`, `ACTIVE`, `SUSPENDED`, `RETIRED`);
- activation and transition sequence/checkpoint references;
- policy version and authorized administrative approvers;
- previous epoch/key fingerprint and transition reason, when applicable.

Every witness claim request must authenticate the broker and be authorized against this exact registered tuple. The witness must reject:
- unknown broker IDs and unregistered credentials;
- a credential presented for another broker;
- a stale, future, suspended, or retired epoch;
- a key fingerprint that differs from the active enrollment record;
- multiple active approval fingerprints for one epoch;
- a broker identity that is already active elsewhere where uniqueness is enforceable;
- local configuration that asks to override witness-authoritative epoch state.

The broker must verify that the approval's existing `key_id` matches the public key used locally and the key fingerprint bound to the authenticated witness session. Any mismatch quarantines signed submissions.

## 4. Protocol-v2 compatibility and future protocol evolution

Protocol v2 signs `key_id` but does not sign `trust_epoch`. Do not claim that protocol v2 cryptographically binds an epoch. The compatibility design is:

1. The broker verifies the protocol-v2 signature and configured public-key fingerprint locally.
2. The broker authenticates to the witness using a separately governed broker credential.
3. The witness authorizes the claim only for the enrolled `broker_id`, current `trust_epoch`, and exact active approval-key fingerprint.
4. The witness records that tuple in the immutable claim and signed checkpoint.
5. The broker verifies the authenticated response binds the same tuple before persisting local state or accepting the request.

This makes the epoch binding dependent on the independently authenticated broker-to-witness channel and witness policy, not on the protocol-v2 signature itself. That limitation must remain explicit.

A future protocol version may add a signed `trust_epoch` field. If pursued, it must:
- use a new protocol version and canonical-payload domain;
- reject v2/v3 downgrade or ambiguous dual-format submissions according to a reviewed transition policy;
- bind broker identity and epoch in the signed approval where appropriate;
- define issuance, expiry, revocation, and offline-verification behavior;
- receive independent review and new field-tampering, downgrade, rotation, and restore tests.

Do not change protocol v2 in place.

## 5. Key and epoch lifecycle state machine

The recommended lifecycle is:

`UNENROLLED → PENDING_ACTIVATION → ACTIVE → ROTATION_PENDING → ACTIVE(new epoch) → RETIRED`

Any integrity, identity, credential, or governance ambiguity transitions the broker to `QUARANTINED`. `SUSPENDED` blocks new claims without deleting historical records.

### Initial activation

1. Verify the broker installation and named system owner through an out-of-band process.
2. Generate or import the approval key under the separately approved custody procedure; do not place private material on the broker.
3. Register the public-key fingerprint, broker ID, broker authentication credential, epoch 1, policy version, and authorized administrators with the independent witness.
4. Require a separately authenticated activation approval; record the activation in the witness append-only audit/checkpoint history.
5. Configure the broker only with the public key and broker authentication material appropriate to its approved custody model.
6. Reconcile the complete legacy ledger/bootstrap before enabling submissions. The broker remains disabled until bootstrap finalization and reconciliation succeed.

### Rotation

1. An authorized governance process requests rotation with a reason and new public-key fingerprint.
2. The new key is independently verified and custody is established before activation.
3. The witness atomically advances the epoch and binds it to the new fingerprint; the prior epoch becomes permanently closed to new claims.
4. The broker enters `QUARANTINED` or `ROTATION_PENDING` during transition. No submissions are accepted under either key until the broker confirms the new authenticated enrollment and checkpoint.
5. The old key is rejected for new submissions after the cutover. Outstanding old-epoch approvals are invalid, not grandfathered.
6. The broker reconciles the complete old-epoch history and new-epoch activation record before returning to `FRESH`.
7. Audit records preserve old/new fingerprints, epochs, approvals, actors, reason, and checkpoint references without exposing private keys.

Do not permit an indefinite overlap where both keys can issue accepted approvals. If availability requires a transition window, it must be separately specified and still have one authoritative epoch at every instant.

### Revocation and emergency disablement

- The witness must support authenticated suspension/revocation of a broker credential or active approval key.
- Emergency disablement must be available to an independently authorized role and must block new claims even if the broker's local configuration is stale.
- Revocation/disablement is monotonic and must be reflected in authenticated witness checkpoints.
- A broker unable to obtain current authenticated status remains disabled; cached "active" state is insufficient.
- Reinstatement requires a new, audited governance action; no local operator command may clear suspension.

### Recovery and retirement

- Lost broker credentials require identity re-proof and explicit revocation of the old credential before a replacement is activated.
- A restored backup with an older local epoch must be rejected against current witness state.
- If the witness is unavailable or identity continuity is uncertain, remain quarantined.
- Retiring a broker permanently closes its active epoch and credential. Reuse of its `broker_id` is prohibited unless a separately reviewed continuity recovery is performed; ordinary replacement should use a new ID.

## 6. Trust separation

Keep these cryptographic roles separate:

| Material | Purpose | Must not be reused as |
|---|---|---|
| Approval private key | Signs approved request payloads; held by approval authority | Broker credential or witness checkpoint key |
| Broker authentication credential | Proves broker identity to witness | Approval private key or witness signing key |
| Witness checkpoint signing key | Authenticates witness checkpoints and proofs | Approval key or broker credential |
| Witness administrative identity | Governs enrollment, rotation, revocation, and recovery | Ordinary broker runtime identity |

The broker should hold only the minimum authentication material needed for its assigned identity. Its custody, rotation, backup, and recovery are independent design decisions and must not be improvised as a static secret in an environment file.

## 7. Fail-closed rules

Signed submissions remain disabled if any of the following occurs:

- broker ID missing, malformed, duplicated, or not authenticated;
- local broker identity differs from witness enrollment;
- witness credential invalid, revoked, or uncertain;
- trust epoch missing, stale, future, rolled back, or not witness-authenticated;
- active key fingerprint missing, ambiguous, or different from the approval/local verifier;
- old and new approval keys appear active for one epoch;
- witness reports suspension, retirement, or pending transition;
- checkpoint signature, identity, epoch, or transition chain cannot be verified;
- restored local state conflicts with witness epoch or activation history;
- witness unavailable, timeout outcome unknown, or revocation status cannot be established.

No local fallback, epoch reset, automatic re-enrollment, silent key replacement, or "accept both keys" recovery is permitted.

## 8. Required synthetic tests

Before runtime integration, extend the fake-witness model with:

1. Broker identity enrollment, duplicate ID/credential rejection, and cross-broker credential misuse.
2. One active key fingerprint per broker/epoch; reject multiple keys and mismatched local key IDs.
3. Monotonic epoch advancement; reject rollback, reuse, skipped/ambiguous transition, and stale claims.
4. Atomic key/epoch activation with old-key rejection immediately after cutover.
5. Suspension/revocation and emergency-disablement checks with stale local cache.
6. Restore of an old local epoch against a newer witness epoch; quarantine.
7. Clone attempt using copied broker ID/credential; reject concurrent duplicate identity.
8. Lost credential recovery requiring old credential revocation and explicit re-proof.
9. Witness outage or unsigned/malformed transition response leaves the broker disabled.
10. Protocol-v2 compatibility: the epoch is not falsely claimed to be signed; witness tuple binding is verified.
11. Future protocol-version test vectors if a signed epoch is proposed; no v2 behavior change.
12. Audit events for activation, rotation, revocation, suspension, recovery, and retirement without secret leakage.

Tests use deterministic fixture IDs and test-only keys/credentials. They do not prove real identity proofing, custody, independent administration, or production security.

## 9. Open decisions for owner and independent reviewer

The following are not silently decided by this design:
- identity proofing and who may enroll or recover a broker;
- whether broker authentication uses a hardware-backed credential, client certificate, or another reviewed proof-of-possession mechanism;
- who owns and administers the independent witness;
- number and independence of approvers for activation, rotation, revocation, and emergency disablement;
- key custody, lifetime, recovery, and permitted overlap policy (this proposal recommends no overlap for accepted claims);
- whether future protocol v3 should sign broker ID and trust epoch;
- epoch retention, privacy, audit access, and legal/operational requirements;
- witness checkpoint cryptographic construction and independent verification.

## 10. Implementation gate

This design is not authorization to implement. Before runtime work, reconcile this proposal with the authenticated-checkpoint design, retry/claim-lookup contract, bootstrap process, retention policy, and the independent security review. Obtain explicit owner approval for permanent credentials, trust administration, provider/hosting, database migration, and host provisioning. Until then, keep the broker witness-free and synthetic-only.


## 11. Authenticated checkpoint design reference

The checkpoint trust root, signing-key lifecycle, append-only history commitment, consistency/inclusion proofs, and independent anti-equivocation requirements are defined in `docs/witness-checkpoint-authentication-design.md`. The broker identity and trust-epoch enrollment described here must be authenticated by that future checkpoint/request protocol; neither a local epoch file nor an unauthenticated witness response is authoritative.
