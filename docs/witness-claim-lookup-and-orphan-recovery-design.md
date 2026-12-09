# Witness claim lookup, exact retry, and orphan recovery design

**Status:** Stage 0 design proposal only; no runtime behavior or recovery authority is approved.
**Baseline:** `27fd077077bc637f434f168e000a1cabeba06262`.
**Related contracts:** `docs/monotonic-witness-protocol-contract.md`; `docs/witness-checkpoint-authentication-design.md`.
**Scope:** Deterministic recovery when a witness claim may have committed but the broker did not complete or acknowledge its local SQLite transaction.

## 1. Security decision

A claim is an irreversible consumption reservation. Claim lookup is a read-only way to discover that reservation; it must never create, alter, release, or reverse one. A lost response is an unknown outcome, not evidence that the witness rejected the claim.

The broker must preserve one immutable mapping from a consumed approval to its original claim and job identity. A retry must recover that mapping or fail closed. It must never create a second job by changing the request ID, generating a new claim ID, or treating an orphan as unused.

This document does not authorize automatic production recovery. It specifies the behavior a future implementation and its synthetic tests must satisfy.

## 2. Deterministic identity and lookup keys

The existing protocol contract defines domain-separated deterministic `job_id` and `claim_id` values. This design relies on those exact derivations; it does not redefine them.

The witness must support authenticated lookup using these scoped identifiers:

- Primary lookup: `(broker_id, trust_epoch, claim_id)`.
- Approval recovery lookup: `(broker_id, trust_epoch, approval_id)`.
- Nonce recovery lookup: `(broker_id, trust_epoch, nonce)`.
- Request recovery lookup: `(broker_id, trust_epoch, request_id)`.

The approval, nonce, and request lookup indexes must each be unique within the broker/epoch scope and resolve to the same immutable claim record. The witness must independently verify the record's `job_id`, `claim_id`, canonical payload digest, requester UID, and identifier bindings before accepting it.

A lookup by approval ID or nonce is necessary when the original request ID was lost by the client. It is not permission to submit a replacement request. If the same approval/nonce resolves to an existing claim whose payload digest differs, the result is a conflict and the broker remains quarantined.

## 3. Logical read-only API

The following operation names are conceptual; they do not select HTTP, RPC, storage, provider, or wire encoding.

### `lookup_claim(broker_id, trust_epoch, lookup_kind, lookup_value)`

Returns exactly one of:

- `FOUND`: the original immutable claim record, its sequence, canonical payload digest, deterministic job/claim IDs, and references to the authenticated checkpoint/history proof.
- `NOT_FOUND_AT_CHECKPOINT`: no matching record exists in the exact authenticated checkpoint snapshot supplied or returned by the operation.
- `CONFLICT`: lookup indexes resolve inconsistently, multiple records match, or identifiers bind to different payloads/claims.
- `UNAUTHORIZED`: caller identity, broker, epoch, or requested lookup scope is not authorized.
- `UNAVAILABLE_OR_UNKNOWN`: the witness cannot provide an authenticated answer.
- `MALFORMED`: invalid lookup kind/value, unsupported schema, or invalid response.

A bare `NOT_FOUND` without a checkpoint identity and authenticated completeness proof is not actionable. The caller must know which immutable snapshot was searched and prove that the relevant history/index is complete through that checkpoint. A not-found result against an old checkpoint cannot establish that a later claim does not exist.

### `lookup_claims_by_identifiers(...)`

An optional batch form may accept a bounded set of typed identifiers and return one result per identifier against one pinned checkpoint. It must preserve per-item outcomes and must not silently omit unknown or conflicting identifiers.

### Read-only and scope constraints

- Lookup authenticates the broker and binds every request to its registered broker ID and trust epoch.
- It is strictly read-only: no sequence allocation, tombstone creation, claim append, claim mutation, cancellation, deletion, or unconsume operation.
- Responses are bound to the authenticated checkpoint digest/tree size and use the inclusion/completeness rules in the checkpoint design.
- Requests, page size, response size, query count, and execution time are bounded.
- Apply rate limits without making a valid claim disappear or changing its state.
- Audit lookup metadata without recording secrets or unnecessary source/customer content.
- Lookup results are retained as part of the witness's immutable history or separately authenticated audit evidence under a reviewed retention policy.

The witness must not expose an unauthenticated global search endpoint or permit one broker to enumerate another broker's claims.

## 4. Exact retry semantics

An exact retry is the same broker, epoch, deterministic claim ID, job ID, approval ID, nonce, request ID, requester UID, and canonical payload digest.

- If the original claim exists and every field matches, return the original record and sequence as `EXACT_REPLAY`; append nothing.
- If none of the unique identifiers has been consumed and the request is otherwise valid, the separate `claim_consumption` operation may append once.
- If any unique identifier is already bound to another claim or payload, return `CONFLICT`; do not append.
- If a lookup finds the approval/nonce but the client presents a different request ID, return the original claim as already consumed for recovery purposes; do not create a new claim.
- If the request ID exists but approval, nonce, requester, or payload differs, return `CONFLICT`.
- If lookup or claim response is uncertain, retain the pending state and retry lookup with the same identifiers after connectivity returns. Do not generate replacements.

The witness must serialize concurrent claim operations and lookup-visible state so two concurrent exact retries converge on one immutable record and one sequence.

## 5. Broker durable state and crash boundaries

The future broker needs a durable pending-operation journal or an equivalently reviewed recovery mechanism. It must record enough authenticated request material before contacting the witness to reconstruct the exact claim after process restart. This local journal is not a freshness authority and cannot replace witness reconciliation.

Required logical states:

| State | Meaning | New signed submissions |
|---|---|---|
| `PREPARED` | Exact canonical request and deterministic IDs durably recorded locally; witness not yet known to have committed | Disabled for this operation until outcome resolved |
| `WITNESS_UNKNOWN` | Request sent; response lost, timeout, or connection interrupted | Disabled |
| `WITNESS_CLAIMED` | Authenticated witness claim exists; local job transaction not yet confirmed | Disabled |
| `LOCAL_COMMITTED` | Job, replay tombstones, and witness reference committed atomically | May be acknowledged after required verification |
| `ORPHANED_CONSUMED` | Witness claim exists but no matching local job transaction exists | Disabled pending governed reconciliation |
| `QUARANTINED` | Identity, payload, checkpoint, local state, or witness result is conflicting/uncertain | Disabled |

The journal must not store private approval keys or broker credentials. Its exact schema, encryption, permissions, retention, and recovery handling are later implementation decisions.

### Failure matrix

| Failure boundary | Required recovery |
|---|---|
| Crash before durable preparation | No witness request may have been sent; restart must prove this from durable ordering before treating it as unclaimed |
| Preparation committed, crash before witness request | Lookup exact IDs; if authenticated complete lookup says absent at current checkpoint, the same prepared claim may be attempted |
| Witness commits, response lost | Lookup by claim ID, then approval ID/nonce if necessary; recover original record |
| Witness commits, local SQLite transaction fails | Mark/preserve `ORPHANED_CONSUMED`; retain consumed status; no job is fabricated and no resubmission is allowed |
| SQLite transaction commits, response to client lost | Lookup/reconcile original claim and return the original job through authenticated status/recovery; never create a duplicate |
| Process restarts with pending journal | Authenticate witness, verify current checkpoint and complete relevant history, then reconcile by deterministic IDs |
| Client retries with a new request ID | Resolve by approval ID/nonce; original approval remains consumed; reject replacement as a new claim |
| Witness unavailable or lookup proof incomplete | Remain `UNVERIFIED`/`QUARANTINED`; do not infer absence or success |
| Local job exists but witness record is absent | Quarantine; do not delete local records or re-append automatically |
| Witness record exists but local job is absent | Orphaned consumed claim; preserve replay tombstone and require governed reconciliation |

## 6. Consumed-without-job handling

A witness claim without a corresponding local job is an expected safe failure mode, not an unused approval and not a successful job.

The future broker must:

1. Verify the claim against the authenticated witness checkpoint, inclusion proof, broker identity, epoch, and complete lookup/history evidence.
2. Verify the exact deterministic identifiers and canonical payload digest.
3. Record the claim as consumed in durable local recovery state, without creating a fabricated job or claiming that execution was accepted.
4. Keep the broker quarantined for new signed submissions until the local consumed-state reconciliation is complete and the approved recovery policy is satisfied.
5. Expose a distinct operator-visible status such as `CONSUMED_NO_LOCAL_JOB`, with the immutable claim reference and reason, without presenting it as a queued/running/completed job.
6. Preserve the original claim and all audit evidence. No operator command may delete it, clear it, decrement sequence, reset the epoch, or mark it unused.

Whether a later operator-approved repair may reconstruct a job record, or whether the orphan remains permanently consumed with no job, is unresolved governance. Any repair must be separately specified, auditable, idempotent, and must not imply that the original build was executed. It must not be automated by this design.

## 7. Retention and boundedness

Claim identity indexes and the evidence needed to resolve exact retries must remain available for at least the full lifetime of the corresponding trust epoch and any longer period required by the final retention decision. No time-based expiry may make a consumed approval appear absent.

Lookup must be bounded by explicit limits for identifier count, page size, response bytes, proof bytes, and execution time. A result that exceeds limits must return an explicit continuation or bounded-error outcome; it must never truncate silently or report `NOT_FOUND_AT_CHECKPOINT` after partial search.

Capacity exhaustion must fail closed for new claims. Read-only lookup and recovery diagnostics should remain available within separately reserved capacity where feasible, without weakening authentication, proof verification, or rate limits. Exact numeric limits remain open pending capacity and retention design.

## 8. Synthetic acceptance tests

Extend the fake-witness and SQLite crash models with deterministic test-only fixtures:

1. Lookup by claim ID returns the exact original immutable record and sequence.
2. Lookup by approval ID, nonce, and request ID resolves to the same record.
3. Unknown identifier returns `NOT_FOUND_AT_CHECKPOINT` only with a pinned authenticated checkpoint and complete index/history proof.
4. An old checkpoint cannot prove current absence after the witness head advances.
5. Exact retry after response loss returns the same claim and does not append a second sequence.
6. Same approval/nonce with a changed request ID returns the original consumed claim or a conflict; never a second claim/job.
7. Same request ID with changed payload, approval, nonce, or requester is rejected as conflict.
8. Concurrent exact retries converge on one claim; concurrent conflicting retries cannot both succeed.
9. Crash after durable preparation but before witness call is distinguished from a lost response after witness commit.
10. Crash after witness commit and before SQLite commit yields `ORPHANED_CONSUMED`, no job, and no replay reopening.
11. Crash after SQLite commit and before client response recovers the original job without duplication.
12. Restart with a pending journal reconstructs the same IDs and never generates replacements.
13. Witness outage, malformed lookup, stale checkpoint, invalid proof, incomplete pages, or equivocation keeps the broker quarantined.
14. Local job without witness claim and witness claim without local job are distinct mismatch cases and both fail closed.
15. Lookup is authenticated, broker/epoch scoped, read-only, bounded, and rate-limited.
16. Capacity pressure never causes silent lookup truncation or false absence.
17. No operator or client operation can delete, unconsume, reset, or replace a claim.
18. No test uses customer source, real credentials, permanent keys, paid services, production witness, or host provisioning.

These tests prove only deterministic model behavior. They do not validate a production API, database isolation, actual fsync/power-loss behavior, cryptographic proofs, key custody, or independent witness operations.

## 9. Open decisions and implementation gates

Before runtime integration, separately decide and review:

- exact durable pending-journal representation and how request bytes are retained safely;
- exact lookup response schema, authenticated request binding, proof format, and checkpoint coupling;
- whether lookup is a distinct endpoint or a query mode on a single authenticated history API;
- operator authorization and evidence required for any orphan repair;
- how long claim indexes and idempotency evidence are retained;
- capacity reservations, rate limits, and availability targets;
- exact status exposure and privacy controls;
- tests against the selected maintained transparency-log and storage libraries.

No provider, API transport, database, credential, permanent key, host, migration, or recovery authority is selected here. The current broker remains witness-free and synthetic-only.
