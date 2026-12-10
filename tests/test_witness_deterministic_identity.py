"""Stage 1 synthetic assurance for deterministic witness claim identities.

These tests exercise only the test-local fake witness. They do not connect to
or modify the production broker, database, witness service, or customer data.
"""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from customizer.runner_approval import canonical_approval_payload
from test_monotonic_witness_model import (
    FakeWitness,
    derive_claim_id,
    derive_job_id,
)

BROKER_ID = "broker-fixture"
TRUST_EPOCH = "epoch-fixture"
REQUESTER_UID = 1001


def _approval_message(*, source_digest: str = "c" * 64) -> dict:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return {
        "protocol_version": "2",
        "request_id": str(uuid4()),
        "operation": "submit",
        "job": {
            "source_snapshot_sha256": source_digest,
            "profile_id": "python-pytest",
            "build_image_digest": "python:3.12-slim@sha256:" + "a" * 64,
            "exporter_image_digest": "busybox@sha256:" + "b" * 64,
            "policy_version": "usc-runner-policy-v1",
            "release_authorized": False,
            "approval": {
                "approval_id": str(uuid4()),
                "issued_at": now.isoformat().replace("+00:00", "Z"),
                "expires_at": (now + timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
                "nonce": str(uuid4()),
                "requester_uid": REQUESTER_UID,
                "key_id": "d" * 64,
                "signature": base64.b64encode(b"0" * 64).decode("ascii"),
            },
        },
    }


def _canonical_digest(message: dict) -> str:
    return hashlib.sha256(canonical_approval_payload(message)).hexdigest()


def _deterministic_record(message: dict) -> dict:
    job = message["job"]
    approval = job["approval"]
    digest = _canonical_digest(message)
    job_id = derive_job_id(
        broker_id=BROKER_ID,
        trust_epoch=TRUST_EPOCH,
        payload_digest=digest,
    )
    claim_id = derive_claim_id(
        broker_id=BROKER_ID,
        trust_epoch=TRUST_EPOCH,
        job_id=job_id,
        request_id=message["request_id"],
        requester_uid=approval["requester_uid"],
    )
    return {
        "record_version": 1,
        "broker_id": BROKER_ID,
        "trust_epoch": TRUST_EPOCH,
        "claim_id": claim_id,
        "job_id": job_id,
        "approval_id": approval["approval_id"],
        "nonce": approval["nonce"],
        "request_id": message["request_id"],
        "payload_digest": digest,
        "requester_uid": approval["requester_uid"],
    }


class DeterministicIdentityWitness(FakeWitness):
    """Test fake that independently enforces identity and digest bindings."""

    def claim_consumption(self, record, *, token="test-token"):
        if not isinstance(record, dict):
            return {"outcome": "INVALID_RECORD"}
        digest = record.get("payload_digest")
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            return {"outcome": "INVALID_IDENTITY"}
        requester_uid = record.get("requester_uid")
        if isinstance(requester_uid, bool) or not isinstance(requester_uid, int) or requester_uid <= 0:
            return {"outcome": "INVALID_IDENTITY"}
        try:
            expected_job = derive_job_id(
                broker_id=record.get("broker_id"),
                trust_epoch=record.get("trust_epoch"),
                payload_digest=digest,
            )
            expected_claim = derive_claim_id(
                broker_id=record.get("broker_id"),
                trust_epoch=record.get("trust_epoch"),
                job_id=expected_job,
                request_id=record.get("request_id"),
                requester_uid=requester_uid,
            )
        except (TypeError, ValueError):
            return {"outcome": "INVALID_IDENTITY"}
        if record.get("job_id") != expected_job or record.get("claim_id") != expected_claim:
            return {"outcome": "INVALID_IDENTITY"}
        return super().claim_consumption(record, token=token)


def test_fake_witness_independently_accepts_canonical_payload_digest_and_derived_ids():
    message = _approval_message()
    record = _deterministic_record(message)
    witness = DeterministicIdentityWitness()
    result = witness.claim_consumption(record)

    assert result["outcome"] == "CLAIMED"
    assert result["record"]["job_id"] == record["job_id"]
    assert result["record"]["claim_id"] == record["claim_id"]
    assert witness.read_checkpoint()["record_count"] == 1


def test_canonical_digest_is_rebuilt_from_protocol_v2_fields_not_transport_request_id():
    message = _approval_message()
    first = _canonical_digest(message)
    changed_transport = {**message, "request_id": str(uuid4())}
    second = _canonical_digest(changed_transport)
    assert first == second

    changed_signed_field = {
        **message,
        "job": {**message["job"], "source_snapshot_sha256": "e" * 64},
    }
    assert _canonical_digest(changed_signed_field) != first


def test_fake_witness_rejects_caller_supplied_job_or_claim_identity():
    record = _deterministic_record(_approval_message())
    witness = DeterministicIdentityWitness()

    wrong_job = {**record, "job_id": "caller-chosen-job"}
    wrong_claim = {**record, "claim_id": "caller-chosen-claim"}

    assert witness.claim_consumption(wrong_job)["outcome"] == "INVALID_IDENTITY"
    assert witness.claim_consumption(wrong_claim)["outcome"] == "INVALID_IDENTITY"
    assert witness.read_checkpoint()["record_count"] == 0


def test_fake_witness_rejects_digest_not_bound_to_deterministic_job_identity():
    record = _deterministic_record(_approval_message())
    witness = DeterministicIdentityWitness()
    altered = {**record, "payload_digest": "0" * 64}

    assert witness.claim_consumption(altered)["outcome"] == "INVALID_IDENTITY"
    assert witness.read_checkpoint()["record_count"] == 0


def test_fake_witness_rejects_malformed_payload_digest_and_boolean_requester_uid():
    record = _deterministic_record(_approval_message())
    witness = DeterministicIdentityWitness()

    assert witness.claim_consumption({**record, "payload_digest": "not-a-digest"})["outcome"] == "INVALID_IDENTITY"
    assert witness.claim_consumption({**record, "requester_uid": True})["outcome"] == "INVALID_IDENTITY"
    assert witness.read_checkpoint()["record_count"] == 0


def test_same_signed_payload_with_changed_transport_request_id_gets_new_claim_not_new_job():
    message = _approval_message()
    retry = {**message, "request_id": str(uuid4())}
    first = _deterministic_record(message)
    second = _deterministic_record(retry)

    assert first["payload_digest"] == second["payload_digest"]
    assert first["job_id"] == second["job_id"]
    assert first["claim_id"] != second["claim_id"]
