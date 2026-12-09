# Witness retention, capacity, monitoring and recovery governance

**Status:** Stage 0 design proposal; owner decisions and qualified review remain required before implementation.
**Finding addressed:** R-08 in `docs/witness-implementation-readiness-review.md`.
**Related contracts:** `docs/monotonic-witness-protocol-contract.md`, `docs/replay-ledger-retention-decision.md`, `docs/retention-and-deletion-policy.md`, `docs/rollback-resistant-restore-design.md`, and the witness identity, checkpoint, lookup and bootstrap designs.
**Scope:** Define immutable replay retention, capacity admission, operational monitoring, witness backup/restore, privacy, incident response and quarantine recovery authority.
**Non-authorization:** No provider, numeric production capacity, retention expiry, deletion, epoch retirement, credential, key, migration, host, production restore or customer-source operation is authorized.

## 1. Security objectives and non-negotiable invariants

1. Every accepted claim and legacy reservation remains effective for the full lifetime of the trust epoch in which it was accepted.
2. Capacity pressure never causes automatic deletion, expiry, compaction, reset, truncation, overwrite or weakening of replay uniqueness.
3. A broker or witness with uncertain history, checkpoint freshness, backup provenance, identity, epoch or key authorization fails closed for new signed submissions.
4. Witness availability and read-only diagnostic availability are distinct from permission to accept new claims.
5. Recovery must preserve immutable history and produce independently reviewable evidence; an operator cannot manually declare a stale or incomplete state fresh.
6. Witness backups are not independent freshness authorities. A backup restore must be reconciled against a separately protected monotonic head or remain quarantined.
7. Privacy minimization must not remove fields required to establish uniqueness, authorization, integrity, accountability or proof continuity.
8. No single ordinary operator can both rewrite witness history and independently authorize the broker to trust that rewritten history.

## 2. Retention classes and lifecycle

| Record class | Required retention | Permitted disposition |
|---|---|---|
| Accepted new-format claims and consumed approval/nonce/request uniqueness records | Immutable for the entire trust-epoch lifetime; retained as proof after epoch retirement according to a separately approved archival policy | No in-epoch deletion, expiry, rewrite or eviction |
| Finalized legacy bootstrap reservations and bootstrap-complete event | Immutable for the epoch lifetime and retained as historical provenance | No mutation or deletion |
| Trust enrollment, key activation/rotation, revocation, disablement and epoch transition events | Immutable audit history; retention must cover all claims and epochs whose validity they govern | Append-only transition only; never rewrite past events |
| Signed checkpoints, consistency/inclusion evidence and finalized receipts | Retain every checkpoint needed to verify current head, prior checkpoint continuity, bootstrap and incident evidence | May be moved to integrity-protected archival storage only after independently verified copies and retrieval tests; never silently discard |
| Incomplete bootstrap staging chunks | Temporary and bounded by an approved staging lifetime/quota | May be cleaned only under the bounded-bootstrap expiry rules; retain an authenticated expiry tombstone |
| Operational metrics and aggregate health data | Bounded, documented retention with no claim payload or secret material | Delete/aggregate under approved privacy policy; must not be used as replay authority |
| Security audit and incident records | Approved, risk-based retention; preserve records required for legal, contractual or security investigation | Controlled disposition only, with access audit and retention hold support |
| Broker job metadata and exported artifacts | Separate from witness replay retention; governed by application and artifact retention policy | May be archived/deleted under a separately approved policy without deleting replay tombstones |

Epoch retirement does not imply immediate deletion. A retired epoch may remain necessary to verify historical approvals, checkpoints, disputes and incident evidence. The minimum archival period and any later disposition must be established by a documented legal/privacy review and must preserve verifiability. If historical proof dependencies cannot be established, retain the records.

## 3. Capacity model and admission behavior

### 3.1 Separate capacity domains

The witness must measure and enforce independent quotas for at least:
- accepted claim/legacy reservation count;
- append-only event and checkpoint count;
- canonical record bytes and total durable storage;
- per-broker and per-epoch usage;
- bootstrap staging bytes, chunks and concurrent sessions;
- lookup/query work and response bytes;
- checkpoint/history proof generation work;
- audit and incident evidence storage.

A single global row-count limit is insufficient: a small number of large records or expensive proof queries can exhaust storage or compute while counts remain low.

### 3.2 No invented production thresholds

This design intentionally sets no numeric production limits. Before implementation, limits must be derived from:
- a measured frozen legacy inventory and realistic growth scenarios;
- canonical serialized record sizes and checkpoint/proof overhead;
- expected request rate, concurrency and lookup/page sizes;
- witness storage durability, replication and backup capacity;
- recovery time objectives and restore/reconciliation throughput;
- staging and audit retention requirements; and
- abuse/rate-limit threat modelling.

The selected values must be versioned, server-enforced, documented, monitored and reviewed before a limit is raised. Clients cannot self-increase their quotas. Quota changes must not change the meaning or retention of existing records.

### 3.3 Admission control

Before accepting a claim, bootstrap chunk or other durable write, the witness must reserve sufficient capacity for the complete atomic operation and its required audit/checkpoint overhead.

- If a hard quota or safe headroom requirement is reached, reject new writes before mutating history.
- A failed admission attempt must not consume an approval, nonce, request ID, sequence number or partial quota reservation.
- An operation whose commit outcome is uncertain must be resolved by exact idempotent lookup/retry; it must not be treated as unconsumed.
- Read-only status and bounded diagnostic queries may remain available under a separately reserved operational budget.
- Security-critical checkpoint verification and incident export need reserved capacity so normal claim traffic cannot starve recovery.
- Lookup and history pagination must be bounded, authenticated, rate-limited and tied to a pinned checkpoint.
- Do not promise that read-only queries remain available under total infrastructure failure; return unavailable/unknown and preserve quarantine.

For the broker, capacity exhaustion or witness quota refusal disables new signed submissions. It does not permit fallback to local-only acceptance, a second witness, a fresh empty database, or a weaker protocol. Existing authorized read-only job inspection remains governed by local authorization and the broker's safe-state rules.

### 3.4 Capacity recovery

Permitted capacity responses, in order:
1. alert and stop new durable writes at the configured hard admission boundary;
2. preserve the immutable witness and broker state;
3. investigate measured storage, proof-generation and growth bottlenecks;
4. add independently reviewed capacity using the same integrity, identity and backup controls;
5. test quota/replication/restore behavior in isolated synthetic fixtures; and
6. resume writes only after an independently verifiable healthy head and explicit authorized operational decision.

Not permitted: delete old claims, shorten retention to regain capacity, reset sequence numbers, start a new empty epoch without a governed transition, disable proof checks, or allow a local-only acceptance mode.

## 4. Monitoring, alerting and independent observation

### 4.1 Required bounded metrics

Expose only bounded operational metadata, such as:
- broker ID and trust epoch identifiers (not secrets);
- witness head sequence, record count, checkpoint age and checkpoint verification status;
- append/storage utilization and remaining admission headroom by quota class;
- staging session count/bytes/age and expiry outcomes;
- lookup latency, proof-generation latency, bounded error counts and rate-limit counts;
- backup age, backup verification result and last successful restore-test identifier;
- broker-to-witness availability and last verified reconciliation checkpoint;
- number and age of quarantined brokers, unresolved consumed-without-job records and recovery cases;
- key/certificate expiry windows and enrollment/revocation status without exposing key material; and
- independent monitor's last observed checkpoint and consistency result.

Metrics must not expose signed approval payloads, private keys, bearer credentials, full nonces, raw requester identifiers, source contents, or unrestricted claim lookup results.

### 4.2 Alert classes

| Severity | Trigger examples | Required response |
|---|---|---|
| Critical | Conflicting signed checkpoints; failed consistency proof; unexpected epoch/key identity; suspected rollback or unauthorized history mutation | Immediately quarantine affected broker/epoch, disable new signed submissions, preserve evidence and invoke security incident procedure |
| High | Witness unavailable beyond approved outage budget; backup freshness/restore verification failure; unresolved consumed-without-job; capacity hard limit or imminent exhaustion | Keep affected submissions disabled; notify designated operator/security owner; investigate without destructive cleanup |
| Medium | Capacity warning threshold; proof/lookup latency degradation; staging sessions nearing expiry; backup age approaching policy maximum | Investigate and plan capacity/maintenance before hard boundary |
| Low | Routine growth, expected key-expiry notice, successful backup/restore test or policy review due | Record and review through normal operations |

Thresholds and outage budgets must be measured and approved, not inferred from defaults. Alert delivery must not be the sole control: the broker itself must fail closed when a required proof, trust state or witness response cannot be verified.

### 4.3 Independent monitoring and equivocation detection

At least one monitor must be administered separately from the witness write authority and broker operator. It must:
- retain previously verified signed checkpoints and their trust chain;
- periodically obtain and verify the current checkpoint and consistency proof;
- compare observations from independent network paths or monitors where feasible;
- detect a checkpoint that conflicts with a previously observed head or presents an invalid history extension;
- alert on rollback, fork, stale head, missing sequence continuity or unexplained trust transition; and
- preserve signed evidence for incident response.

A monitor is not an authority to rewrite or repair history. It must not automatically bless a new checkpoint after detecting a fork. Monitoring independence, credential custody and failure domains must be reviewed; two processes under the same administrator/credential boundary do not constitute independent oversight.

## 5. Backup, restore and disaster recovery

### 5.1 Witness backup requirements

A backup must capture a consistent, provider-supported snapshot of the complete witness state required to verify:
- append-only records and uniqueness indexes;
- broker identity and epoch enrollment bindings;
- approval, broker-authentication and witness-signing key references or protected key material;
- checkpoints, signing-key history and revocation events;
- bootstrap manifests, finalized receipts and any still-live staging state;
- audit and incident records needed for accountability; and
- schema/version and configuration required to interpret the snapshot.

Secrets must be protected by a separately governed key-management and recovery process. Do not put plaintext private keys or bearer credentials into ordinary database backups or CI artifacts.

### 5.2 Restore is not freshness

A restored witness database can be structurally valid and internally consistent yet stale. Therefore:
1. A restored instance starts isolated and read-only, with claim writes disabled.
2. Verify backup provenance, integrity, schema, key identity and restore logs.
3. Compare its history against the latest independently retained/observed signed checkpoint and required consistency proof.
4. Verify that the restored head is not behind or forked from the independently observed monotonic head.
5. Reconcile every missing suffix record from an independently trusted source, if a separately reviewed replication/recovery design supports it.
6. If no trustworthy current head or complete suffix is available, do not promote the restored witness. Keep brokers quarantined and preserve evidence.
7. A new witness signing key or new epoch is not a shortcut around unresolved history. Any trust transition requires a separately authorized, authenticated transition record and a verified old/new trust binding.

A database-local sequence counter, timestamp, file modification time, backup label, successful SQL integrity check or backup checksum alone is not independent freshness evidence.

### 5.3 Restore testing

Before any production use, run periodic isolated restore tests using synthetic data and test-only keys. Verify:
- restored records and uniqueness indexes match the selected snapshot;
- checkpoint signatures and key-history validation succeed;
- the restored checkpoint is reconciled to a separately retained later head;
- stale restore, missing suffix, altered backup and conflicting fork cases fail closed;
- recovery does not reset sequence numbers or discard reservations;
- backup encryption/access controls and key recovery are exercised; and
- measured restore and reconciliation times meet approved recovery objectives.

Test frequency, retention, RPO/RTO and responsible parties remain explicit owner/security decisions. No production restore drill is authorized by this design.

## 6. Privacy, access control and audit

### 6.1 Data minimization

Retain the minimum canonical identifiers and cryptographic commitments required for uniqueness and verification. Do not copy source files, source code, approval private keys, raw credentials, or unnecessary personal data into the witness.

Requester UID, broker identity, approval ID, nonce and request ID can be linkable operational identifiers. Protect them with least-privilege access, encryption in transit/at rest where supported, access logging and bounded query responses. Public transparency outputs should expose only what the threat model and privacy review explicitly approve; a Merkle commitment does not make disclosed leaf data private.

### 6.2 Role separation

Define distinct roles for:
- **Broker operator:** operates the broker but cannot rewrite witness history or unilaterally change epoch trust.
- **Witness service operator:** maintains availability/storage but cannot silently alter signed history or approve broker trust transitions alone.
- **Trust/approval authority:** authorizes broker enrollment, key-to-epoch binding, revocation and epoch transitions under a documented approval process.
- **Independent monitor/auditor:** verifies checkpoints and history; read-only, with no write or recovery authority.
- **Incident/recovery authority:** approves narrowly scoped quarantine disposition under multi-person control; cannot bypass cryptographic proof or erase history.

No role should possess an unreviewed combination of witness history rewrite capability, checkpoint signing authority, broker trust-root modification and sole recovery approval. Actual separation must be demonstrated in provider IAM and key custody, not just represented by role names.

### 6.3 Audit requirements

Record security-relevant actions as append-only or independently integrity-protected events, including enrollment/rotation/revocation, policy/limit changes, backup and restore, checkpoint verification, capacity admission refusal, quarantine, operator access, incident decisions and recovery disposition.

Audit events must identify the actor/role, action, target broker/epoch, decision, reason code, relevant checkpoint/incident reference and time source. Do not log secret material or full approval payloads. Audit-log integrity and retention must not depend solely on the administrator whose actions are being audited.

## 7. Outage, compromise and incident response

### 7.1 Witness outage

- The broker must not accept signed submissions without the required authenticated witness response/checkpoint proof.
- Preserve pending operation identity and exact retry material securely; do not generate replacement IDs to escape ambiguity.
- Return a bounded unavailable/unknown result and keep new submissions disabled.
- Local status/result operations may continue only under existing peer authorization and safe-state checks; do not imply witness freshness.
- Resume only after authenticated recovery and reconciliation against a verified current checkpoint.

### 7.2 Suspected witness compromise or equivocation

1. Disable affected broker/epoch submissions and prevent automatic trust refresh.
2. Preserve all observed signed checkpoints, proofs, logs and relevant broker state.
3. Notify independent monitor, trust authority and incident authority through separate channels.
4. Determine whether the issue is availability, key compromise, unauthorized epoch transition, history rewrite or fork.
5. Do not accept a replacement checkpoint solely because it is signed by a currently configured key if that key's trust is in question.
6. Require independent cryptographic and administrative review before any trust transition.
7. Record the incident disposition and preserve old history and proof dependencies.

### 7.3 Capacity or storage incident

Stop durable writes before unsafe storage exhaustion. Do not delete or compact claims. Preserve the witness head, broker pending operations and storage evidence. Restore service only after storage integrity, checkpoint continuity, admission controls and monitoring are verified.

## 8. Quarantine and recovery authority

Quarantine is a safety state, not a user-facing error flag. It disables new signed submissions for the affected broker/epoch while preserving permitted read-only diagnostics.

A recovery case must contain:
- immutable incident/case ID;
- affected broker ID and epoch;
- last independently verified checkpoint and monitor observations;
- local broker checkpoint and SQLite provenance;
- exact pending claim/lookup/bootstrap identifiers, where applicable;
- proof verification and history-continuity results;
- suspected cause and impact assessment;
- proposed disposition and why it does not erase or duplicate consumption;
- operator identities, approvals and timestamps; and
- post-recovery verification evidence.

Required authority model:
- one operator may detect, declare and maintain quarantine;
- a recovery proposal requires a separate reviewer;
- a trust/epoch-changing or history-sensitive disposition requires at least two authorized people from distinct roles, including the designated trust authority;
- no operator may approve their own recovery proposal;
- independent monitoring must confirm the resulting checkpoint/history before a broker is considered for reactivation; and
- final reactivation requires explicit owner authorization under the approved operating policy.

The minimum two-person model is a design recommendation, not a claim that current infrastructure implements quorum. Exact role identities, quorum, emergency contact, break-glass controls and legal accountability require owner and qualified security review.

Permitted outcomes are:
1. **Remain quarantined:** evidence is incomplete, history conflicts, or authority is unavailable.
2. **Resume against verified current history:** only after the original state is proven current and all pending operations are reconciled without mutation.
3. **Governed trust transition:** only through an authenticated, independently reviewed epoch/key transition that preserves old history and proves the new trust binding.

Not permitted: clear quarantine with a database edit, delete an orphan claim, reset a witness, recreate an empty broker identity, accept an unproven checkpoint, or declare a stale restore fresh.

## 9. Synthetic acceptance and operational-readiness tests

Before any runtime integration, strengthen the synthetic model to demonstrate:
1. Every accepted claim/legacy reservation survives broker and witness restart and simulated backup/restore.
2. No capacity threshold or quota refusal deletes, expires or mutates existing reservations.
3. Admission refusal occurs before any sequence, claim, nonce, request or partial-chunk mutation.
4. Exact retries after ambiguous commit outcomes return the original immutable result.
5. Separate quotas are enforced for records, bytes, staging, lookup/proof work and audit capacity.
6. Read-only diagnostic reserve remains bounded and does not bypass authorization.
7. A stale but structurally valid witness restore is rejected against a separately retained checkpoint.
8. Missing suffix, fork, conflicting checkpoint, wrong signer, revoked key and unknown epoch keep brokers quarantined.
9. Independent monitor detects rollback/equivocation and does not auto-bless a replacement head.
10. Unauthorized role combinations cannot perform trust transitions or clear quarantine.
11. Recovery approval cannot be self-approved and requires the defined independent roles.
12. Audit records cover capacity refusal, backup/restore, quarantine, key transition and recovery decisions without leaking secrets.
13. Privacy tests verify that metrics and public errors omit raw payloads, private keys, bearer credentials and unnecessary requester data.
14. Witness outage and total diagnostic-capacity exhaustion return unavailable/unknown without local-only acceptance.
15. No test uses customer source, production data, real credentials, permanent keys, paid infrastructure or production witness services.

These are fixture/model tests only. They do not prove cloud IAM separation, hardware key custody, physical durability, independent administration, alert delivery, legal compliance or real disaster recovery.

## 10. Decisions still required

Before implementation, the owner and qualified reviewers must explicitly settle:
- provider and administration model, including genuine separation of duties;
- numeric per-broker/global quotas, warning/hard thresholds, rate limits and outage budgets;
- epoch lifetime and historical archive retention/disposition, including legal/privacy review;
- backup frequency, immutable/offline copy strategy, encryption/key recovery and restore-test cadence;
- recovery objectives (RPO/RTO) and accountable on-call/incident roles;
- privacy classification, permitted transparency disclosure and audit access;
- monitoring independence and alert delivery/failure escalation;
- multi-person recovery quorum and break-glass controls; and
- the operational evidence required before a broker can be reactivated.

No defaults are silently selected in this proposal. Numeric thresholds must be evidence-based and owner-approved.

## 11. Explicit non-authorization

This document does not choose a provider, set numeric production quotas, authorize retention expiry/deletion/compaction, retire an epoch, create keys or credentials, modify runtime, migrate SQLite, provision infrastructure, restore production data, or enable customer-source processing.

The broker remains witness-free. The current SQLite implementation still cannot automatically detect a valid stale backup. If broker or witness freshness is uncertain, signed submissions remain disabled pending controlled review.
