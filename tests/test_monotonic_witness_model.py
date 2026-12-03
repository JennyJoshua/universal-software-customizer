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
