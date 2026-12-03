"""Synthetic-only executable model of the monotonic witness contract.

This fake is deliberately test-local: it has no network, persistence, credentials,
broker integration, or production security properties. It tests the contract's
claim uniqueness, idempotency, ordering, checkpoint consistency, and fail-closed
responses before any runtime integration is considered.
"""
from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest


class FakeWitness:
    def __init__(self, *, broker_id="broker-fixture", trust_epoch="epoch-fixture", token="test-token"):
        self.broker_id = broker_id
        self.trust_epoch = trust_epoch
        self._token = token
        self._records = []
        self._by_claim = {}
        self._unique = {"approval_id": {}, "nonce": {}, "request_id": {}}
        self._lock = threading.Lock()
        self.available = True

    def _authenticate(self, token, broker_id, trust_epoch):
        if not self.available:
            return "UNAVAILABLE_OR_UNKNOWN"
        if token != self._token or broker_id != self.broker_id or trust_epoch != self.trust_epoch:
            return "UNAUTHORIZED"
        return None

    def claim_consumption(self, record, *, token="test-token"):
        with self._lock:
            error = self._authenticate(token, record.get("broker_id"), record.get("trust_epoch"))
            if error:
                return {"outcome": error}
            required = {
                "record_version", "broker_id", "trust_epoch", "claim_id", "job_id",
                "approval_id", "nonce", "request_id", "payload_digest", "requester_uid",
            }
            if not isinstance(record, dict) or set(record) != required:
                return {"outcome": "INVALID_RECORD"}
            if record["record_version"] != 1 or not all(
                isinstance(record[key], str) and record[key]
                for key in ("claim_id", "job_id", "approval_id", "nonce", "request_id", "payload_digest")
            ):
                return {"outcome": "INVALID_RECORD"}
            if isinstance(record["requester_uid"], bool) or not isinstance(record["requester_uid"], int) or record["requester_uid"] <= 0:
                return {"outcome": "INVALID_RECORD"}

            canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
            existing = self._by_claim.get(record["claim_id"])
            if existing is not None:
                if existing["canonical"] == canonical:
                    return {"outcome": "EXACT_REPLAY", "record": deepcopy(existing["record"])}
                return {"outcome": "CONFLICT"}

            for field, index in self._unique.items():
                owner = index.get(record[field])
                if owner is not None:
                    return {"outcome": "CONFLICT"}

            stored = deepcopy(record)
            stored["sequence"] = len(self._records) + 1
            stored["claimed_at"] = f"synthetic-{stored['sequence']}"
            entry = {"canonical": canonical, "record": stored}
            self._records.append(entry)
            self._by_claim[record["claim_id"]] = entry
            for field, index in self._unique.items():
                index[record[field]] = record["claim_id"]
            return {"outcome": "CLAIMED", "record": deepcopy(stored)}

    def read_checkpoint(self, *, token="test-token", broker_id="broker-fixture", trust_epoch="epoch-fixture"):
        with self._lock:
            error = self._authenticate(token, broker_id, trust_epoch)
            if error:
                return {"outcome": error}
            records = [entry["record"] for entry in self._records]
            canonical = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
            return {
                "outcome": "OK",
                "broker_id": self.broker_id,
                "trust_epoch": self.trust_epoch,
                "sequence": len(records),
                "record_count": len(records),
                "history_digest": hashlib.sha256(canonical).hexdigest(),
                "records": deepcopy(records),
            }


def _canonical_identity(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def derive_job_id(*, broker_id, trust_epoch, payload_digest):
    digest = hashlib.sha256(
        b"usc-job-id-v1\x00" + _canonical_identity({
            "broker_id": broker_id,
            "trust_epoch": trust_epoch,
            "payload_digest": payload_digest,
        })
    ).hexdigest()
    return "usc-job-id-v1:" + digest


def derive_claim_id(*, broker_id, trust_epoch, job_id, request_id, requester_uid):
    digest = hashlib.sha256(
        b"usc-claim-id-v1\x00" + _canonical_identity({
            "broker_id": broker_id,
            "trust_epoch": trust_epoch,
            "job_id": job_id,
            "request_id": request_id,
            "requester_uid": requester_uid,
        })
    ).hexdigest()
    return "usc-claim-id-v1:" + digest


def test_stable_job_and_claim_identities_survive_client_or_broker_process_recreation():
    inputs = {
        "broker_id": "broker-fixture",
        "trust_epoch": "epoch-fixture",
        "payload_digest": "d" * 64,
    }
    # Recomputing after a simulated restart yields the same identities.
    first_job = derive_job_id(**inputs)
    restarted_job = derive_job_id(**dict(inputs))
    assert first_job == restarted_job

    claim_inputs = {
        "broker_id": inputs["broker_id"],
        "trust_epoch": inputs["trust_epoch"],
        "job_id": first_job,
        "request_id": "request-fixture",
        "requester_uid": 1001,
    }
    first_claim = derive_claim_id(**claim_inputs)
    restarted_claim = derive_claim_id(**dict(claim_inputs))
    assert first_claim == restarted_claim

    # A changed request ID cannot create a different job for the same signed approval.
    changed_request_claim = derive_claim_id(**{**claim_inputs, "request_id": "different-request"})
    changed_uid_claim = derive_claim_id(**{**claim_inputs, "requester_uid": 1002})
    changed_epoch_claim = derive_claim_id(**{**claim_inputs, "trust_epoch": "new-epoch"})
    changed_broker_claim = derive_claim_id(**{**claim_inputs, "broker_id": "other-broker"})
    assert changed_request_claim != first_claim
    assert changed_uid_claim != first_claim
    assert changed_epoch_claim != first_claim
    assert changed_broker_claim != first_claim
    assert derive_job_id(**inputs) == first_job

    # The job identity is bound to the exact broker trust context and payload.
    assert derive_job_id(**{**inputs, "trust_epoch": "new-epoch"}) != first_job
    assert derive_job_id(**{**inputs, "payload_digest": "e" * 64}) != first_job

def claim(**overrides):
    record = {
        "record_version": 1,
        "broker_id": "broker-fixture",
        "trust_epoch": "epoch-fixture",
        "claim_id": "claim-1",
        "job_id": "job-1",
        "approval_id": "approval-1",
        "nonce": "nonce-1",
        "request_id": "request-1",
        "payload_digest": "a" * 64,
        "requester_uid": 1001,
    }
    record.update(overrides)
    return record


def test_fake_witness_appends_once_and_returns_identical_record_for_exact_retry():
    witness = FakeWitness()
    first = witness.claim_consumption(claim())
    retry = witness.claim_consumption(claim())
    assert first["outcome"] == "CLAIMED"
    assert retry["outcome"] == "EXACT_REPLAY"
    assert first["record"] == retry["record"]
    assert first["record"]["sequence"] == 1
    checkpoint = witness.read_checkpoint()
    assert checkpoint["record_count"] == checkpoint["sequence"] == 1


@pytest.mark.parametrize("field", ["approval_id", "nonce", "request_id"])
def test_fake_witness_rejects_reuse_of_each_consumed_identifier(field):
    witness = FakeWitness()
    assert witness.claim_consumption(claim())["outcome"] == "CLAIMED"
    changed = claim(claim_id="claim-2", job_id="job-2", **{field: claim()[field]})
    assert witness.claim_consumption(changed)["outcome"] == "CONFLICT"
    assert witness.read_checkpoint()["record_count"] == 1


def test_fake_witness_rejects_same_claim_id_with_changed_payload():
    witness = FakeWitness()
    assert witness.claim_consumption(claim())["outcome"] == "CLAIMED"
    assert witness.claim_consumption(claim(payload_digest="b" * 64))["outcome"] == "CONFLICT"
    assert witness.read_checkpoint()["record_count"] == 1


def test_fake_witness_rejects_wrong_broker_epoch_and_token():
    witness = FakeWitness()
    assert witness.claim_consumption(claim(broker_id="other"), token="test-token")["outcome"] == "UNAUTHORIZED"
    assert witness.claim_consumption(claim(trust_epoch="old-epoch"), token="test-token")["outcome"] == "UNAUTHORIZED"
    assert witness.claim_consumption(claim(), token="wrong-token")["outcome"] == "UNAUTHORIZED"
    assert witness.read_checkpoint()["record_count"] == 0


def test_fake_witness_rejects_invalid_record_shapes_and_requester_uid():
    witness = FakeWitness()
    assert witness.claim_consumption({**claim(), "unexpected": "field"})["outcome"] == "INVALID_RECORD"
    assert witness.claim_consumption(claim(requester_uid=True))["outcome"] == "INVALID_RECORD"
    assert witness.claim_consumption(claim(requester_uid=0))["outcome"] == "INVALID_RECORD"
    assert witness.read_checkpoint()["record_count"] == 0


def test_fake_witness_serializes_concurrent_claims_for_same_approval():
    witness = FakeWitness()
    def submit(index):
        return witness.claim_consumption(claim(
            claim_id=f"claim-{index}", job_id=f"job-{index}",
            nonce=f"nonce-{index}", request_id=f"request-{index}",
        ))["outcome"]
    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(submit, range(12)))
    assert outcomes.count("CLAIMED") == 1
    assert outcomes.count("CONFLICT") == 11
    assert witness.read_checkpoint()["record_count"] == 1


def test_fake_witness_assigns_strictly_increasing_sequences_and_stable_checkpoint():
    witness = FakeWitness()
    for index in range(1, 4):
        result = witness.claim_consumption(claim(
            claim_id=f"claim-{index}", job_id=f"job-{index}",
            approval_id=f"approval-{index}", nonce=f"nonce-{index}",
            request_id=f"request-{index}",
        ))
        assert result["outcome"] == "CLAIMED"
        assert result["record"]["sequence"] == index
    first = witness.read_checkpoint()
    second = witness.read_checkpoint()
    assert first == second
    assert first["sequence"] == first["record_count"] == 3
    assert [record["sequence"] for record in first["records"]] == [1, 2, 3]


def test_fake_witness_unavailability_is_not_reported_as_rejection_or_success():
    witness = FakeWitness()
    witness.available = False
    assert witness.claim_consumption(claim())["outcome"] == "UNAVAILABLE_OR_UNKNOWN"
    assert witness.read_checkpoint()["outcome"] == "UNAVAILABLE_OR_UNKNOWN"
    witness.available = True
    assert witness.claim_consumption(claim())["outcome"] == "CLAIMED"


def test_checkpoint_digest_commits_to_ordered_record_history():
    witness = FakeWitness()
    for index in range(1, 3):
        witness.claim_consumption(claim(
            claim_id=f"claim-{index}", job_id=f"job-{index}",
            approval_id=f"approval-{index}", nonce=f"nonce-{index}",
            request_id=f"request-{index}",
        ))
    checkpoint = witness.read_checkpoint()
    altered = deepcopy(checkpoint["records"])
    altered.reverse()
    altered_digest = hashlib.sha256(
        json.dumps(altered, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert altered_digest != checkpoint["history_digest"]


# The following SQLite model is deliberately test-local. It exercises real
# sqlite3 transaction/backup semantics, but is not wired to the production broker.
import sqlite3


class FakeSQLiteState:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("""
            CREATE TABLE consumed (
                claim_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                approval_id TEXT NOT NULL UNIQUE,
                nonce TEXT NOT NULL UNIQUE,
                request_id TEXT NOT NULL UNIQUE,
                payload_digest TEXT NOT NULL,
                trust_epoch TEXT NOT NULL
            )
        """)
        self.db.execute("""
            CREATE TABLE jobs (
                job_id TEXT PRIMARY KEY,
                claim_id TEXT NOT NULL UNIQUE
            )
        """)
        self.db.commit()

    def persist(self, record, *, create_job=True, fail_before_commit=False):
        try:
            self.db.execute("BEGIN")
            self.db.execute(
                """INSERT INTO consumed
                   (claim_id, job_id, approval_id, nonce, request_id, payload_digest, trust_epoch)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (record["claim_id"], record["job_id"], record["approval_id"],
                 record["nonce"], record["request_id"], record["payload_digest"],
                 record["trust_epoch"]),
            )
            if create_job:
                self.db.execute(
                    "INSERT INTO jobs (job_id, claim_id) VALUES (?, ?)",
                    (record["job_id"], record["claim_id"]),
                )
            if fail_before_commit:
                raise RuntimeError("synthetic crash before SQLite commit")
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def has_job(self, job_id):
        return self.db.execute(
            "SELECT 1 FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone() is not None

    def consumed_rows(self):
        return self.db.execute(
            """SELECT claim_id, job_id, approval_id, nonce, request_id,
                      payload_digest, trust_epoch FROM consumed ORDER BY claim_id"""
        ).fetchall()

    def job_rows(self):
        return self.db.execute(
            "SELECT job_id, claim_id FROM jobs ORDER BY job_id"
        ).fetchall()

    def snapshot(self):
        target = FakeSQLiteState()
        self.db.backup(target.db)
        return target

    @classmethod
    def from_snapshot(cls, snapshot):
        restored = cls()
        snapshot.db.backup(restored.db)
        return restored


def _sqlite_record(base=None, **overrides):
    value = claim(**(base or {}))
    value.update(overrides)
    return value


def reconcile_synthetic_state(witness, local):
    """Reconcile all witness rows; missing jobs stay quarantined, never fabricated."""
    checkpoint = witness.read_checkpoint()
    if checkpoint["outcome"] != "OK":
        return "QUARANTINED"

    witness_by_claim = {r["claim_id"]: r for r in checkpoint["records"]}
    local_by_claim = {row[0]: row for row in local.consumed_rows()}
    local_jobs = {row[0]: row[1] for row in local.job_rows()}
    quarantine = False

    # A local claim absent from authenticated witness history is an unexplained extra.
    if set(local_by_claim) - set(witness_by_claim):
        quarantine = True

    for claim_id, record in witness_by_claim.items():
        expected = (
            record["claim_id"], record["job_id"], record["approval_id"],
            record["nonce"], record["request_id"], record["payload_digest"],
            record["trust_epoch"],
        )
        actual = local_by_claim.get(claim_id)
        if actual is None:
            # Preserve irreversible consumption locally, but do not invent a job.
            try:
                local.persist(record, create_job=False)
            except sqlite3.IntegrityError:
                quarantine = True
            quarantine = True
        elif actual != expected:
            quarantine = True

        if local_jobs.get(record["job_id"]) != claim_id:
            quarantine = True

    for job_id, claim_id in local.job_rows():
        if claim_id not in witness_by_claim or witness_by_claim[claim_id]["job_id"] != job_id:
            quarantine = True

    return "QUARANTINED" if quarantine else "FRESH"


def _deterministic_record(*, approval_id, nonce, request_id, payload_digest, requester_uid=1001):
    broker_id = "broker-fixture"
    trust_epoch = "epoch-fixture"
    job_id = derive_job_id(
        broker_id=broker_id, trust_epoch=trust_epoch, payload_digest=payload_digest
    )
    claim_id = derive_claim_id(
        broker_id=broker_id, trust_epoch=trust_epoch, job_id=job_id,
        request_id=request_id, requester_uid=requester_uid,
    )
    return claim(
        broker_id=broker_id, trust_epoch=trust_epoch, job_id=job_id,
        claim_id=claim_id, approval_id=approval_id, nonce=nonce,
        request_id=request_id, payload_digest=payload_digest,
        requester_uid=requester_uid,
    )


def _submit_synthetic(witness, local, record, *, lose_response=False):
    if reconcile_synthetic_state(witness, local) != "FRESH":
        return "QUARANTINED"
    result = witness.claim_consumption(record)
    if result["outcome"] not in ("CLAIMED", "EXACT_REPLAY"):
        return result["outcome"]
    if local.has_job(record["job_id"]):
        return "ALREADY_ACCEPTED"
    local.persist(record)
    return "RESPONSE_LOST" if lose_response else "ACCEPTED"


def test_witness_commit_with_lost_response_retries_exactly_once():
    witness = FakeWitness()
    local = FakeSQLiteState()
    record = _deterministic_record(
        approval_id="approval-lost-response", nonce="nonce-lost-response",
        request_id="request-lost-response", payload_digest="b" * 64,
    )
    assert reconcile_synthetic_state(witness, local) == "FRESH"
    first = witness.claim_consumption(record)  # witness commits; response is discarded
    assert first["outcome"] == "CLAIMED"
    retry = witness.claim_consumption(record)
    assert retry["outcome"] == "EXACT_REPLAY"
    local.persist(record)
    assert local.has_job(record["job_id"])
    assert witness.read_checkpoint()["record_count"] == 1
    assert len(local.job_rows()) == 1


def test_witness_claim_then_sqlite_rollback_preserves_consumption_and_quarantines():
    witness = FakeWitness()
    local = FakeSQLiteState()
    record = _deterministic_record(
        approval_id="approval-sqlite-rollback", nonce="nonce-sqlite-rollback",
        request_id="request-sqlite-rollback", payload_digest="c" * 64,
    )
    assert reconcile_synthetic_state(witness, local) == "FRESH"
    assert witness.claim_consumption(record)["outcome"] == "CLAIMED"
    with pytest.raises(RuntimeError, match="synthetic crash"):
        local.persist(record, fail_before_commit=True)

    assert local.job_rows() == []
    assert reconcile_synthetic_state(witness, local) == "QUARANTINED"
    # Recovery persists a consumed tombstone, but never fabricates a successful job.
    assert len(local.consumed_rows()) == 1
    assert local.job_rows() == []
    assert _submit_synthetic(witness, local, record) == "QUARANTINED"
    assert witness.read_checkpoint()["record_count"] == 1


def test_sqlite_commit_then_lost_response_recovers_original_job_without_duplicate():
    witness = FakeWitness()
    local = FakeSQLiteState()
    record = _deterministic_record(
        approval_id="approval-commit-response", nonce="nonce-commit-response",
        request_id="request-commit-response", payload_digest="d" * 64,
    )
    assert _submit_synthetic(witness, local, record, lose_response=True) == "RESPONSE_LOST"
    restarted = FakeSQLiteState.from_snapshot(local.snapshot())
    assert reconcile_synthetic_state(witness, restarted) == "FRESH"
    assert _submit_synthetic(witness, restarted, record) == "ALREADY_ACCEPTED"
    assert len(restarted.job_rows()) == 1
    assert witness.read_checkpoint()["record_count"] == 1


def test_stale_sqlite_backup_missing_later_witness_claim_is_quarantined():
    witness = FakeWitness()
    local = FakeSQLiteState()
    assert reconcile_synthetic_state(witness, local) == "FRESH"
    stale_backup = local.snapshot()

    later = _deterministic_record(
        approval_id="approval-after-backup", nonce="nonce-after-backup",
        request_id="request-after-backup", payload_digest="e" * 64,
    )
    assert _submit_synthetic(witness, local, later) == "ACCEPTED"

    restored = FakeSQLiteState.from_snapshot(stale_backup)
    assert reconcile_synthetic_state(witness, restored) == "QUARANTINED"
    assert len(restored.consumed_rows()) == 1
    assert restored.job_rows() == []
    assert _submit_synthetic(witness, restored, later) == "QUARANTINED"
    assert witness.read_checkpoint()["record_count"] == 1


def test_current_sqlite_backup_matching_witness_history_is_fresh_and_replay_safe():
    witness = FakeWitness()
    local = FakeSQLiteState()
    record = _deterministic_record(
        approval_id="approval-current-backup", nonce="nonce-current-backup",
        request_id="request-current-backup", payload_digest="f" * 64,
    )
    assert _submit_synthetic(witness, local, record) == "ACCEPTED"
    current_backup = local.snapshot()
    restored = FakeSQLiteState.from_snapshot(current_backup)
    assert reconcile_synthetic_state(witness, restored) == "FRESH"
    assert _submit_synthetic(witness, restored, record) == "ALREADY_ACCEPTED"
    assert len(restored.job_rows()) == 1
    assert witness.read_checkpoint()["record_count"] == 1
