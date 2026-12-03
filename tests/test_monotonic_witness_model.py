"""Synthetic-only executable model of the monotonic witness contract.

This fake is deliberately test-local: it has no network, persistence, credentials,
broker integration, or production security properties. It tests the contract's
claim uniqueness, idempotency, ordering, checkpoint consistency, and fail-closed
responses before any runtime integration is considered.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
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


def _valid_synthetic_checkpoint(checkpoint, *, broker_id="broker-fixture", trust_epoch="epoch-fixture"):
    """Validate the fake checkpoint envelope and ordered history commitment."""
    required = {
        "outcome", "broker_id", "trust_epoch", "sequence",
        "record_count", "history_digest", "records",
    }
    if not isinstance(checkpoint, dict) or set(checkpoint) != required:
        return False
    if checkpoint["outcome"] != "OK":
        return False
    if checkpoint["broker_id"] != broker_id or checkpoint["trust_epoch"] != trust_epoch:
        return False
    records = checkpoint["records"]
    if not isinstance(records, list):
        return False
    if checkpoint["sequence"] != len(records) or checkpoint["record_count"] != len(records):
        return False
    canonical = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(canonical).hexdigest() != checkpoint["history_digest"]:
        return False

    seen_claims = set()
    seen_approvals = set()
    seen_nonces = set()
    seen_requests = set()
    required_record = {
        "record_version", "broker_id", "trust_epoch", "claim_id", "job_id",
        "approval_id", "nonce", "request_id", "payload_digest", "requester_uid",
        "sequence", "claimed_at",
    }
    for expected_sequence, record in enumerate(records, start=1):
        if not isinstance(record, dict) or set(record) != required_record:
            return False
        if record.get("record_version") != 1 or record.get("sequence") != expected_sequence:
            return False
        if not isinstance(record.get("claimed_at"), str) or not record["claimed_at"]:
            return False
        if record.get("broker_id") != broker_id or record.get("trust_epoch") != trust_epoch:
            return False
        requester_uid = record.get("requester_uid")
        if isinstance(requester_uid, bool) or not isinstance(requester_uid, int) or requester_uid <= 0:
            return False
        try:
            expected_job = derive_job_id(
                broker_id=broker_id, trust_epoch=trust_epoch,
                payload_digest=record["payload_digest"],
            )
            expected_claim = derive_claim_id(
                broker_id=broker_id, trust_epoch=trust_epoch, job_id=expected_job,
                request_id=record["request_id"], requester_uid=requester_uid,
            )
        except (KeyError, TypeError, ValueError):
            return False
        if record.get("job_id") != expected_job or record.get("claim_id") != expected_claim:
            return False
        for field, seen in (
            ("claim_id", seen_claims), ("approval_id", seen_approvals),
            ("nonce", seen_nonces), ("request_id", seen_requests),
        ):
            value = record.get(field)
            if not isinstance(value, str) or not value or value in seen:
                return False
            seen.add(value)
    return True


def reconcile_synthetic_state(witness, local):
    """Reconcile all witness rows; missing jobs stay quarantined, never fabricated."""
    checkpoint = witness.read_checkpoint()
    if not _valid_synthetic_checkpoint(checkpoint):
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


class AlteredCheckpointWitness:
    def __init__(self, witness, mutate):
        self.witness = witness
        self.mutate = mutate

    def read_checkpoint(self):
        checkpoint = self.witness.read_checkpoint()
        if checkpoint["outcome"] == "OK":
            checkpoint = deepcopy(checkpoint)
            self.mutate(checkpoint)
        return checkpoint


def _two_claim_witness_and_local():
    witness = FakeWitness()
    local = FakeSQLiteState()
    for index, digest in enumerate(("1" * 64, "2" * 64), start=1):
        record = _deterministic_record(
            approval_id=f"approval-checkpoint-{index}",
            nonce=f"nonce-checkpoint-{index}",
            request_id=f"request-checkpoint-{index}",
            payload_digest=digest,
        )
        assert _submit_synthetic(witness, local, record) == "ACCEPTED"
    return witness, local


@pytest.mark.parametrize("mutation", [
    lambda checkpoint: checkpoint["records"].pop(),
    lambda checkpoint: checkpoint["records"].reverse(),
    lambda checkpoint: checkpoint["records"].append(deepcopy(checkpoint["records"][0])),
    lambda checkpoint: checkpoint["records"][0].update(payload_digest="0" * 64),
    lambda checkpoint: checkpoint.update(history_digest="0" * 64),
    lambda checkpoint: checkpoint.update(sequence=checkpoint["sequence"] - 1),
    lambda checkpoint: checkpoint.update(record_count=checkpoint["record_count"] + 1),
    lambda checkpoint: checkpoint["records"][0].update(trust_epoch="other-epoch"),
    lambda checkpoint: checkpoint["records"][0].update(broker_id="other-broker"),
])
def test_checkpoint_truncation_reordering_duplication_and_tampering_fail_closed(mutation):
    witness, local = _two_claim_witness_and_local()
    altered = AlteredCheckpointWitness(witness, mutation)
    assert reconcile_synthetic_state(altered, local) == "QUARANTINED"


def test_malformed_or_incomplete_checkpoint_fails_closed_without_exception():
    witness, local = _two_claim_witness_and_local()
    malformed = AlteredCheckpointWitness(witness, lambda checkpoint: checkpoint.pop("records"))
    assert reconcile_synthetic_state(malformed, local) == "QUARANTINED"


def test_witness_outage_and_authentication_failure_keep_state_quarantined():
    witness, local = _two_claim_witness_and_local()
    witness.available = False
    assert reconcile_synthetic_state(witness, local) == "QUARANTINED"
    witness.available = True
    wrong_epoch = AlteredCheckpointWitness(
        witness, lambda checkpoint: checkpoint.update(trust_epoch="old-epoch")
    )
    assert reconcile_synthetic_state(wrong_epoch, local) == "QUARANTINED"


def test_local_extra_consumption_not_present_in_witness_is_quarantined():
    witness, local = _two_claim_witness_and_local()
    extra = _deterministic_record(
        approval_id="approval-local-extra", nonce="nonce-local-extra",
        request_id="request-local-extra", payload_digest="3" * 64,
    )
    local.persist(extra)
    assert reconcile_synthetic_state(witness, local) == "QUARANTINED"



class FakePagedWitness(FakeWitness):
    def read_claims(self, *, after_sequence, through_checkpoint, page_size=2):
        current = self.read_checkpoint()
        if current["outcome"] != "OK":
            return {"outcome": current["outcome"]}
        if (
            through_checkpoint.get("sequence") != current["sequence"]
            or through_checkpoint.get("history_digest") != current["history_digest"]
        ):
            return {"outcome": "CHECKPOINT_MISMATCH"}
        records = [
            record for record in current["records"]
            if after_sequence < record["sequence"] <= through_checkpoint["sequence"]
        ][:page_size]
        next_after = records[-1]["sequence"] if records else after_sequence
        return {
            "outcome": "OK",
            "after_sequence": after_sequence,
            "through_sequence": through_checkpoint["sequence"],
            "checkpoint_sequence": current["sequence"],
            "checkpoint_digest": current["history_digest"],
            "records": deepcopy(records),
            "next_after_sequence": next_after,
            "complete": next_after == through_checkpoint["sequence"],
        }


def read_paginated_synthetic_history(witness, *, page_size=2):
    """Fetch a complete history bound to one checkpoint; reject gaps and cursor tricks."""
    checkpoint = witness.read_checkpoint()
    if not _valid_synthetic_checkpoint(checkpoint):
        return None
    expected_sequence = checkpoint["sequence"]
    collected = []
    cursor = 0
    while cursor < expected_sequence:
        page = witness.read_claims(
            after_sequence=cursor, through_checkpoint=checkpoint, page_size=page_size
        )
        required = {
            "outcome", "after_sequence", "through_sequence", "checkpoint_sequence",
            "checkpoint_digest", "records", "next_after_sequence", "complete",
        }
        if not isinstance(page, dict) or set(page) != required or page["outcome"] != "OK":
            return None
        if (
            page["after_sequence"] != cursor
            or page["through_sequence"] != expected_sequence
            or page["checkpoint_sequence"] != checkpoint["sequence"]
            or page["checkpoint_digest"] != checkpoint["history_digest"]
        ):
            return None
        records = page["records"]
        if not isinstance(records, list) or not records:
            return None
        if len(records) > page_size:
            return None
        wanted = list(range(cursor + 1, cursor + len(records) + 1))
        if [r.get("sequence") if isinstance(r, dict) else None for r in records] != wanted:
            return None
        next_cursor = page["next_after_sequence"]
        if next_cursor != wanted[-1] or next_cursor <= cursor:
            return None
        if page["complete"] != (next_cursor == expected_sequence):
            return None
        collected.extend(records)
        cursor = next_cursor

    if len(collected) != checkpoint["record_count"]:
        return None
    reconstructed = dict(checkpoint)
    reconstructed["records"] = collected
    if not _valid_synthetic_checkpoint(reconstructed):
        return None
    return collected


def reconcile_paginated_synthetic_state(witness, local, *, page_size=2):
    records = read_paginated_synthetic_history(witness, page_size=page_size)
    if records is None:
        return "QUARANTINED"
    checkpoint = witness.read_checkpoint()
    # Bind the second read to the same checkpoint; a changed head is ambiguous.
    if not _valid_synthetic_checkpoint(checkpoint):
        return "QUARANTINED"
    if (
        checkpoint["sequence"] != len(records)
        or checkpoint["history_digest"] != hashlib.sha256(
            json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    ):
        return "QUARANTINED"

    witness_by_claim = {r["claim_id"]: r for r in records}
    local_by_claim = {row[0]: row for row in local.consumed_rows()}
    local_jobs = {row[0]: row[1] for row in local.job_rows()}
    if set(local_by_claim) - set(witness_by_claim):
        return "QUARANTINED"
    for claim_id, record in witness_by_claim.items():
        expected = (
            record["claim_id"], record["job_id"], record["approval_id"],
            record["nonce"], record["request_id"], record["payload_digest"],
            record["trust_epoch"],
        )
        if local_by_claim.get(claim_id) != expected:
            return "QUARANTINED"
        if local_jobs.get(record["job_id"]) != claim_id:
            return "QUARANTINED"
    for job_id, claim_id in local.job_rows():
        if claim_id not in witness_by_claim or witness_by_claim[claim_id]["job_id"] != job_id:
            return "QUARANTINED"
    return "FRESH"


class AlteredPageWitness:
    def __init__(self, witness, mutate):
        self.witness = witness
        self.mutate = mutate

    def read_checkpoint(self):
        return self.witness.read_checkpoint()

    def read_claims(self, **kwargs):
        page = self.witness.read_claims(**kwargs)
        if page.get("outcome") == "OK":
            page = deepcopy(page)
            self.mutate(page)
        return page


def _five_claim_paged_fixture():
    witness = FakePagedWitness()
    local = FakeSQLiteState()
    for index in range(1, 6):
        record = _deterministic_record(
            approval_id=f"approval-page-{index}",
            nonce=f"nonce-page-{index}",
            request_id=f"request-page-{index}",
            payload_digest=str(index) * 64,
        )
        assert _submit_synthetic(witness, local, record) == "ACCEPTED"
    return witness, local


def test_paginated_witness_history_reconciles_all_pages_against_one_checkpoint():
    witness, local = _five_claim_paged_fixture()
    records = read_paginated_synthetic_history(witness, page_size=2)
    assert records is not None
    assert [record["sequence"] for record in records] == [1, 2, 3, 4, 5]
    assert reconcile_paginated_synthetic_state(witness, local, page_size=2) == "FRESH"


@pytest.mark.parametrize("mutation", [
    lambda page: page["records"].pop(0),
    lambda page: page["records"].reverse(),
    lambda page: page["records"].append(deepcopy(page["records"][0])),
    lambda page: page.update(after_sequence=page["after_sequence"] + 1),
    lambda page: page.update(checkpoint_digest="0" * 64),
    lambda page: page.update(checkpoint_sequence=page["checkpoint_sequence"] - 1),
    lambda page: page.update(next_after_sequence=page["after_sequence"]),
    lambda page: page.update(complete=not page["complete"]),
])
def test_paginated_history_rejects_missing_duplicate_reordered_or_unbound_pages(mutation):
    witness, _ = _five_claim_paged_fixture()
    altered = AlteredPageWitness(witness, mutation)
    assert read_paginated_synthetic_history(altered, page_size=2) is None


def test_paginated_history_rejects_empty_page_before_checkpoint_high_watermark():
    witness, _ = _five_claim_paged_fixture()
    altered = AlteredPageWitness(witness, lambda page: page.update(records=[], next_after_sequence=page["after_sequence"]))
    assert read_paginated_synthetic_history(altered, page_size=2) is None


def test_paginated_history_rejects_witness_checkpoint_change_between_reads():
    witness, local = _five_claim_paged_fixture()

    class AdvancingWitness(FakePagedWitness):
        def __init__(self):
            super().__init__()
            self._reads = 0

        def read_checkpoint(self):
            self._reads += 1
            checkpoint = super().read_checkpoint()
            if self._reads == 2:
                extra = _deterministic_record(
                    approval_id="approval-race", nonce="nonce-race",
                    request_id="request-race", payload_digest="a" * 64,
                )
                self.claim_consumption(extra)
            return checkpoint

    advancing = AdvancingWitness()
    # The local database matches the original five claims, but a moving witness head
    # during reconciliation is ambiguous and must not be marked fresh.
    for record in witness.read_checkpoint()["records"]:
        original_claim = {
            key: value for key, value in record.items()
            if key not in ("sequence", "claimed_at")
        }
        advancing.claim_consumption(original_claim)
    assert reconcile_paginated_synthetic_state(advancing, local, page_size=2) == "QUARANTINED"
