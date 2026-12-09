# Approval authority and signing-key governance — decision proposal

**Status:** Design proposal for owner and independent-review discussion; not an approved operational policy.
**Applies to:** Stage 1 synthetic-only signed-submission prototype.
**Execution boundary:** Documentation only. No keys, identities, signing service, approval UI, runtime policy, or production authority are created.

## 1. Current trust boundary

The current verifier checks a signed protocol-v2 payload against a configured Ed25519 public key, validates bounded fields and expiry, and binds the local requester to the expected Unix peer UID. This demonstrates that a configured key signed the canonical payload and that the local broker caller matches the configured OS identity.

It does not establish which human approved the request, whether that person had authority, whether approval was informed or voluntary, whether the signing key was protected from misuse, whether a key was revoked at signing time, or whether the audit record proves the complete decision. CI-generated keys and synthetic identities are test fixtures, not permanent approval authority.

## 2. Governance principles

1. **Named authority:** Every approval role has a documented owner, scope, and delegation boundary.
2. **Separation of duties:** The requester should not silently become the sole approver for consequential actions.
3. **Explicit intent:** The approver sees the exact action, target, scope, risk, and expiry.
4. **Least privilege:** Authority is limited by action type, project, environment, and duration.
5. **No implied consent:** A valid signature proves key use, not human consent or policy compliance.
6. **Fail closed:** Missing, ambiguous, expired, revoked, or unverifiable authority blocks the operation.
7. **Auditable lifecycle:** Issuance, approval, signing, rotation, revocation, recovery, and emergency disablement are recorded without exposing private keys.
8. **Rollback resistance:** Backup restoration must not reactivate a retired key or roll governance state backwards.

## 3. Roles to define before implementation

- **System owner:** Accountable for platform risk and approval policy.
- **Requester:** Submits a bounded action request and supporting context.
- **Approver:** Reviews and authorizes the exact request within delegated limits.
- **Key custodian:** Controls signing-key access and lifecycle operations.
- **Operator:** Runs and monitors the broker/host but cannot grant approval merely by operating it.
- **Independent reviewer:** Assesses design and evidence; is not automatically an approver or operator.

Any combination of roles in a small deployment must be documented. High-impact actions may require a second independent approver or another compensating control.

## 4. What an approval must bind

A future signed approval contract should bind at minimum:
- unique approval ID and one-time nonce;
- request ID and canonical request digest;
- exact action and resource/target identifiers;
- repository/project identity and immutable revision where applicable;
- environment and permitted execution boundary;
- requester identity and approver identity/role references;
- policy version and approval scope;
- issued-at and expiry timestamps with defined clock-skew rules;
- key ID and key epoch/generation;
- explicit constraints such as command class, resource ceiling, or artifact destination.

Changing any security-relevant field must invalidate the signature. Unknown policy versions and unrecognized action classes must be rejected.

## 5. Key custody and storage options

| Option | Potential use | Important limitations |
|---|---|---|
| Offline owner-held key | Low-volume manual signing | Manual process, availability and backup risks |
| OS-protected service key | Automated local service | Host root/kernel compromise can expose or misuse it |
| Hardware-backed key | Stronger resistance to key extraction | Availability, recovery, compatibility, and possible cost |
| Managed external signing service | Central policy and audit integration | Network dependency, service trust, expanded attack surface, possible cost |

Do not generate or install a permanent key until custody, recovery, authorized signers, and revocation are agreed. Never store private keys in the repository, CI logs, ordinary application configuration, or user-facing artifacts.

## 6. Key lifecycle

A governed lifecycle must specify:
- **Creation:** who authorizes creation, how identity is verified, and how the public-key fingerprint is registered.
- **Activation:** who approves activation, permitted environments/actions, and effective time.
- **Overlap:** whether old and new keys may both be accepted during a bounded transition.
- **Rotation:** maximum lifetime, triggers, transition, and handling of outstanding approvals.
- **Revocation:** who can revoke, propagation time, and invalidation of cached trust.
- **Emergency disablement:** an independently accessible kill switch that blocks new approvals when compromise is suspected.
- **Retirement:** proof old keys and approvals remain rejected, including after backup restore.
- **Recovery:** identity checks, dual control where appropriate, and a procedure that cannot silently recreate authority.

Key ID/epoch must be covered by the signed payload. Active epoch/revocation state must be protected against rollback; a database backup alone is insufficient evidence that restored trust is current.

## 7. Approval workflow and evidence

Before a consequential action, the approver should see what will happen and why; exact target and immutable version; side effects and reversibility; production/customer-data/financial/external impact; approval time limit and constraints; and requester/approver identity and role.

Audit evidence should record canonical request digest, approval ID, signer/key ID and epoch, policy version, timestamps, decision, and verification outcome. Do not log private keys or unnecessary sensitive payloads. Define access, retention, integrity, export, and incident-review rules separately from replay tombstones.

## 8. Threats and required controls

| Threat | Minimum design response |
|---|---|
| Signing key copied or misused | Restricted custody, monitoring, revocation, emergency disablement |
| Operator abuses host access | Separate approval authority, host hardening, external review, audit |
| Request altered after approval | Canonical digest and exact-field signature verification |
| Approver identity spoofed | Strong identity verification and authenticated approval channel |
| Old key accepted after rotation | Key ID/epoch enforcement and rollback-resistant trust state |
| Backup restores revoked key | Restore gate reconciles current revocation/epoch state or stays offline |
| Approval replay | Durable nonce/request replay protection and bounded validity |
| Approval scope widened | Exact action/resource/environment binding; reject unknown fields or policy versions |

## 9. Required tests and independent review

Before implementation or pilot use, test unauthorized requester/approver rejection; separation-of-duties rules; signature rejection after signed-field mutation; expired, revoked, unknown, and retired key rejection; rotation overlap and retirement; emergency disablement under normal/degraded connectivity; backup restore after rotation/revocation; clock skew and expiry boundaries; audit completeness without secret leakage; and fail-closed behavior when authority/revocation state is unavailable.

A security reviewer should inspect the threat model, key custody, identity proofing, host boundary, recovery procedure, and test evidence. CI passing is not a substitute for independent assessment.

## 10. Decisions required before implementation

The owner and independent reviewer must agree on:
1. who may request, approve, operate, review, and hold keys;
2. which action classes require one or multiple approvers;
3. how approver identity and delegated authority are established;
4. where keys are held and who can access or recover them;
5. key lifetime, rotation, revocation, and emergency-disablement rules;
6. how authority state survives backup/restore without rollback;
7. audit evidence, privacy, retention, and incident response;
8. whether a production signing service is justified and affordable.

Until approved, retain the synthetic-only test-key boundary. Do not create permanent keys, claim human approval, enable customer-source execution, or authorize a customer pilot.


## 11. Witness trust-epoch compatibility clarification

The current protocol-v2 approval payload includes `key_id` but does not include `trust_epoch`. This governance proposal's earlier recommendation that key ID/epoch be covered by the signed payload is therefore a future protocol-evolution requirement, not a property of v2. Do not retrofit the field into v2 or claim it is signed today.

For the witness design, use a witness-authoritative enrollment binding of `(broker_id, trust_epoch, exact protocol-v2 key_id fingerprint)`, authenticated by a separately governed broker credential. The witness must authorize each claim against that tuple and include it in authenticated claim/checkpoint evidence. A future signed epoch requires a new protocol version, explicit downgrade/transition rules, and independent review. See `docs/witness-broker-identity-and-trust-epoch-design.md`.
