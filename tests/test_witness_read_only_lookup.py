"""Synthetic-only tests for authenticated, read-only witness claim lookup."""
from __future__ import annotations

from copy import deepcopy

from test_monotonic_witness_model import FakeWitness, claim


class ReadOnlyLookupWitness(FakeWitness):
    """Small test fixture implementing lookup against one exact checkpoint."""

    def lookup(self, *, field, value, checkpoint, token="test-token",
               broker_id="broker-fixture", trust_epoch="epoch-fixture"):
        error = self._authenticate(token, broker_id, trust_epoch)
        if error:
            return {"outcome": error}
        if field not in {"claim_id", "approval_id", "nonce", "request_id"}:
            return {"outcome": "MALFORMED"}
        if not isinstance(value, str) or not value:
            return {"outcome": "MALFORMED"}

        current = self.read_checkpoint(
            token=token, broker_id=broker_id, trust_epoch=trust_epoch
        )
        if current.get("outcome") != "OK":
            return {"outcome": current.get("outcome", "UNAVAILABLE_OR_UNKNOWN")}
        if not isinstance(checkpoint, dict):
            return {"outcome": "MALFORMED"}
        if (
            checkpoint.get("sequence") != current["sequence"]
            or checkpoint.get("history_digest") != current["history_digest"]
            or checkpoint.get("broker_id") != broker_id
            or checkpoint.get("trust_epoch") != trust_epoch
        ):
            return {"outcome": "STALE_CHECKPOINT"}

        matches = [row for row in current["records"] if row.get(field) == value]
        if not matches:
            return {
                "outcome": "NOT_FOUND_AT_CHECKPOINT",
                "sequence": current["sequence"],
                "history_digest": current["history_digest"],
            }
        if len(matches) != 1:
            return {"outcome": "CONFLICT"}
        return {
            "outcome": "FOUND",
            "record": deepcopy(matches[0]),
            "sequence": current["sequence"],
            "history_digest": current["history_digest"],
        }


def _append_one(witness):
    record = claim()
    result = witness.claim_consumption(record)
    assert result["outcome"] == "CLAIMED"
    return result["record"]


def test_lookup_by_claim_approval_nonce_and_request_returns_same_immutable_record():
    witness = ReadOnlyLookupWitness()
    original = _append_one(witness)
    checkpoint = witness.read_checkpoint()

    for field in ("claim_id", "approval_id", "nonce", "request_id"):
        result = witness.lookup(
            field=field, value=original[field], checkpoint=checkpoint
        )
        assert result["outcome"] == "FOUND"
        assert result["record"] == original
        assert result["sequence"] == checkpoint["sequence"]
        assert result["history_digest"] == checkpoint["history_digest"]


def test_changed_transport_request_id_recovers_original_claim_without_second_claim():
    witness = ReadOnlyLookupWitness()
    original = _append_one(witness)
    checkpoint = witness.read_checkpoint()

    # A retry may have lost the original envelope. Approval/nonce lookup recovers
    # the consumed record; it does not create a replacement with a new request ID.
    recovered = witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=checkpoint
    )
    assert recovered["outcome"] == "FOUND"
    assert recovered["record"]["request_id"] == original["request_id"]

    replacement = {
        **claim(),
        "claim_id": "claim-replacement",
        "job_id": "job-replacement",
        "request_id": "new-transport-request",
        "approval_id": original["approval_id"],
        "nonce": original["nonce"],
    }
    assert witness.claim_consumption(replacement)["outcome"] == "CONFLICT"
    assert witness.read_checkpoint()["record_count"] == 1


def test_lookup_is_read_only_and_does_not_allocate_sequences_or_consume_identifiers():
    witness = ReadOnlyLookupWitness()
    original = _append_one(witness)
    before = witness.read_checkpoint()

    found = witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=before
    )
    absent = witness.lookup(
        field="approval_id", value="approval-not-present", checkpoint=before
    )
    after = witness.read_checkpoint()

    assert found["outcome"] == "FOUND"
    assert absent["outcome"] == "NOT_FOUND_AT_CHECKPOINT"
    assert after == before
    assert after["sequence"] == 1
    assert after["record_count"] == 1


def test_not_found_requires_the_current_complete_checkpoint():
    witness = ReadOnlyLookupWitness()
    old_checkpoint = witness.read_checkpoint()
    _append_one(witness)

    result = witness.lookup(
        field="approval_id",
        value="approval-never-seen",
        checkpoint=old_checkpoint,
    )
    assert result["outcome"] == "STALE_CHECKPOINT"
    assert "NOT_FOUND_AT_CHECKPOINT" != result["outcome"]


def test_lookup_rejects_wrong_broker_epoch_token_and_unavailable_witness():
    witness = ReadOnlyLookupWitness()
    original = _append_one(witness)
    checkpoint = witness.read_checkpoint()

    assert witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=checkpoint,
        token="wrong-token",
    )["outcome"] == "UNAUTHORIZED"
    assert witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=checkpoint,
        trust_epoch="old-epoch",
    )["outcome"] == "UNAUTHORIZED"
    assert witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=checkpoint,
        broker_id="other-broker",
    )["outcome"] == "UNAUTHORIZED"

    witness.available = False
    assert witness.lookup(
        field="approval_id", value=original["approval_id"], checkpoint=checkpoint,
    )["outcome"] == "UNAVAILABLE_OR_UNKNOWN"


def test_lookup_rejects_unknown_identifier_types_and_empty_values():
    witness = ReadOnlyLookupWitness()
    checkpoint = witness.read_checkpoint()

    assert witness.lookup(
        field="requester_uid", value="1001", checkpoint=checkpoint
    )["outcome"] == "MALFORMED"
    assert witness.lookup(
        field="approval_id", value="", checkpoint=checkpoint
    )["outcome"] == "MALFORMED"
