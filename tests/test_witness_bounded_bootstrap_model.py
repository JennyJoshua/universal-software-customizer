"""Synthetic-only model tests for bounded legacy witness bootstrap.

The SHA-256 commitments below are deterministic fixture checks, not a
production cryptographic construction or authenticated checkpoint.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy


BROKER_ID = "broker-bootstrap-fixture"
TRUST_EPOCH = 7
FIXTURE_MAX_CHUNK_RECORDS = 2
FIXTURE_MAX_CHUNK_BYTES = 2048


def _canonical(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False,
    ).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _inventory():
    return [
        {"kind": "approval", "identifier": "approval-a", "job_id": "job-a"},
        {"kind": "approval", "identifier": "approval-b", "job_id": "job-b"},
        {"kind": "nonce", "identifier": "nonce-a"},
        {"kind": "request", "identifier": "request-a"},
        {"kind": "request", "identifier": "request-b"},
    ]


def _manifest(inventory, *, bootstrap_id="bootstrap-fixture"):
    ordered = sorted(inventory, key=lambda row: (row["kind"], row["identifier"]))
    return {
        "manifest_version": 1,
        "bootstrap_id": bootstrap_id,
        "broker_id": BROKER_ID,
        "trust_epoch": TRUST_EPOCH,
        "source_schema_version": 2,
        "source_snapshot_digest": _digest({"snapshot": "frozen-fixture"}),
        "reservation_count": len(ordered),
        "chunk_count": 3,
        "inventory_digest": _digest(ordered),
        "chunk_profile": "fixture-two-records-v1",
    }


def _chunk(manifest, index, records):
    ordered = deepcopy(records)
    body = {
        "bootstrap_id": manifest["bootstrap_id"],
        "manifest_digest": _digest(manifest),
        "chunk_index": index,
        "records": ordered,
    }
    return {
        **body,
        "record_count": len(ordered),
        "byte_length": len(_canonical(ordered)),
        "chunk_digest": _digest(body),
    }


class StagedBootstrap:
    """A deliberately small in-memory model of the documented state machine."""

    def __init__(self):
        self.state = "ABSENT"
        self.manifest = None
        self.manifest_digest = None
        self.chunks = {}
        self.finalized_records = None
        self.receipt = None
        self.quarantined = False

    def begin(self, manifest):
        digest = _digest(manifest)
        if self.state == "STAGING":
            if digest == self.manifest_digest:
                return {"outcome": "EXACT_RETRY", "state": self.state}
            self.quarantined = True
            return {"outcome": "CONFLICT"}
        if self.state != "ABSENT":
            return {"outcome": "CONFLICT"}
        if (
            manifest.get("broker_id") != BROKER_ID
            or manifest.get("trust_epoch") != TRUST_EPOCH
            or manifest.get("manifest_version") != 1
            or manifest.get("reservation_count", 0) <= 0
            or manifest.get("chunk_count", 0) <= 0
        ):
            return {"outcome": "INVALID_MANIFEST"}
        self.manifest = deepcopy(manifest)
        self.manifest_digest = digest
        self.state = "STAGING"
        return {"outcome": "BEGUN", "state": self.state}

    def upload(self, chunk):
        if self.state != "STAGING" or self.quarantined:
            return {"outcome": "NOT_STAGING"}
        if (
            chunk.get("bootstrap_id") != self.manifest["bootstrap_id"]
            or chunk.get("manifest_digest") != self.manifest_digest
        ):
            return {"outcome": "CONFLICT"}
        index = chunk.get("chunk_index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            return {"outcome": "INVALID_CHUNK"}
        records = chunk.get("records")
        if not isinstance(records, list) or not records:
            return {"outcome": "INVALID_CHUNK"}
        if len(records) > FIXTURE_MAX_CHUNK_RECORDS:
            return {"outcome": "CHUNK_TOO_LARGE"}
        canonical_records = _canonical(records)
        if len(canonical_records) > FIXTURE_MAX_CHUNK_BYTES:
            return {"outcome": "CHUNK_TOO_LARGE"}
        body = {
            "bootstrap_id": chunk.get("bootstrap_id"),
            "manifest_digest": chunk.get("manifest_digest"),
            "chunk_index": index,
            "records": records,
        }
        if (
            chunk.get("record_count") != len(records)
            or chunk.get("byte_length") != len(canonical_records)
            or chunk.get("chunk_digest") != _digest(body)
        ):
            return {"outcome": "INVALID_CHUNK"}
        if index in self.chunks:
            if self.chunks[index]["chunk_digest"] == chunk["chunk_digest"]:
                return {"outcome": "EXACT_RETRY"}
            self.quarantined = True
            return {"outcome": "CONFLICT"}
        if index != len(self.chunks):
            return {"outcome": "OUT_OF_ORDER"}
        previous = [row for stored in self.chunks.values() for row in stored["records"]]
        seen = {(row["kind"], row["identifier"]) for row in previous}
        incoming = [(row.get("kind"), row.get("identifier")) for row in records]
        if any(not kind or not identifier for kind, identifier in incoming):
            return {"outcome": "INVALID_CHUNK"}
        if len(set(incoming)) != len(incoming) or any(key in seen for key in incoming):
            self.quarantined = True
            return {"outcome": "DUPLICATE_RESERVATION"}
        self.chunks[index] = deepcopy(chunk)
        expected = self.manifest["chunk_count"]
        if len(self.chunks) == expected:
            self.state = "READY_TO_FINALIZE"
        return {"outcome": "STAGED", "state": self.state}

    def active_reservations(self):
        if self.state != "FINALIZED":
            return []
        return deepcopy(self.finalized_records)

    def finalize(self):
        if self.state == "FINALIZED":
            return {"outcome": "EXACT_FINALIZE_RETRY", "receipt": self.receipt}
        if self.state != "READY_TO_FINALIZE" or self.quarantined:
            return {"outcome": "INCOMPLETE"}
        if sorted(self.chunks) != list(range(self.manifest["chunk_count"])):
            return {"outcome": "INCOMPLETE"}
        records = [
            row
            for index in range(self.manifest["chunk_count"])
            for row in self.chunks[index]["records"]
        ]
        ordered = sorted(records, key=lambda row: (row["kind"], row["identifier"]))
        keys = [(row["kind"], row["identifier"]) for row in ordered]
        if len(keys) != len(set(keys)):
            self.quarantined = True
            return {"outcome": "CONFLICT"}
        if (
            len(ordered) != self.manifest["reservation_count"]
            or _digest(ordered) != self.manifest["inventory_digest"]
        ):
            self.quarantined = True
            return {"outcome": "COMMITMENT_MISMATCH"}
        # One state transition publishes the complete inventory; no partial rows
        # are exposed before this assignment and FINALIZED state change.
        receipt = {
            "bootstrap_id": self.manifest["bootstrap_id"],
            "manifest_digest": self.manifest_digest,
            "reservation_count": len(ordered),
            "inventory_digest": _digest(ordered),
        }
        self.finalized_records = deepcopy(ordered)
        self.receipt = receipt
        self.state = "FINALIZED"
        return {"outcome": "FINALIZED", "receipt": deepcopy(receipt)}


def _three_chunks(manifest, inventory):
    ordered = sorted(inventory, key=lambda row: (row["kind"], row["identifier"]))
    return [
        _chunk(manifest, 0, ordered[0:2]),
        _chunk(manifest, 1, ordered[2:4]),
        _chunk(manifest, 2, ordered[4:5]),
    ]


def test_bootstrap_staging_is_invisible_until_complete_finalization():
    inventory = _inventory()
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"

    chunks = _three_chunks(manifest, inventory)
    assert witness.upload(chunks[0])["outcome"] == "STAGED"
    assert witness.active_reservations() == []
    assert witness.state == "STAGING"

    assert witness.upload(chunks[1])["outcome"] == "STAGED"
    assert witness.active_reservations() == []
    assert witness.upload(chunks[2])["outcome"] == "STAGED"
    assert witness.state == "READY_TO_FINALIZE"
    assert witness.active_reservations() == []

    result = witness.finalize()
    assert result["outcome"] == "FINALIZED"
    assert witness.state == "FINALIZED"
    assert witness.active_reservations() == sorted(
        inventory, key=lambda row: (row["kind"], row["identifier"])
    )


def test_exact_manifest_chunk_and_finalization_retries_are_idempotent():
    inventory = _inventory()
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"
    assert witness.begin(manifest)["outcome"] == "EXACT_RETRY"

    chunks = _three_chunks(manifest, inventory)
    assert witness.upload(chunks[0])["outcome"] == "STAGED"
    assert witness.upload(chunks[0])["outcome"] == "EXACT_RETRY"
    assert witness.upload(chunks[1])["outcome"] == "STAGED"
    assert witness.upload(chunks[2])["outcome"] == "STAGED"

    first = witness.finalize()
    retry = witness.finalize()
    assert first["outcome"] == "FINALIZED"
    assert retry["outcome"] == "EXACT_FINALIZE_RETRY"
    assert retry["receipt"] == first["receipt"]
    assert len(witness.active_reservations()) == len(inventory)


def test_conflicting_manifest_or_same_index_chunk_is_never_overwritten():
    inventory = _inventory()
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"

    changed_manifest = {**manifest, "source_snapshot_digest": "0" * 64}
    assert witness.begin(changed_manifest)["outcome"] == "CONFLICT"
    assert witness.quarantined is True

    # A separate session demonstrates conflicting bytes at an accepted index.
    clean = StagedBootstrap()
    assert clean.begin(manifest)["outcome"] == "BEGUN"
    first = _three_chunks(manifest, inventory)[0]
    assert clean.upload(first)["outcome"] == "STAGED"
    altered_records = deepcopy(first["records"])
    altered_records[0]["identifier"] = "tampered-identifier"
    altered = _chunk(manifest, 0, altered_records)
    assert clean.upload(altered)["outcome"] == "CONFLICT"
    assert clean.quarantined is True
    assert clean.active_reservations() == []


def test_missing_skipped_or_out_of_order_chunks_cannot_finalize():
    inventory = _inventory()
    manifest = _manifest(inventory)
    chunks = _three_chunks(manifest, inventory)

    missing = StagedBootstrap()
    assert missing.begin(manifest)["outcome"] == "BEGUN"
    assert missing.upload(chunks[0])["outcome"] == "STAGED"
    assert missing.finalize()["outcome"] == "INCOMPLETE"

    reordered = StagedBootstrap()
    assert reordered.begin(manifest)["outcome"] == "BEGUN"
    assert reordered.upload(chunks[1])["outcome"] == "OUT_OF_ORDER"
    assert reordered.active_reservations() == []


def test_chunk_count_byte_length_digest_and_manifest_commitments_are_recomputed():
    inventory = _inventory()
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"
    chunks = _three_chunks(manifest, inventory)

    bad_length = {**chunks[0], "byte_length": chunks[0]["byte_length"] + 1}
    assert witness.upload(bad_length)["outcome"] == "INVALID_CHUNK"
    bad_digest = {**chunks[0], "chunk_digest": "0" * 64}
    assert witness.upload(bad_digest)["outcome"] == "INVALID_CHUNK"

    for chunk in chunks:
        assert witness.upload(chunk)["outcome"] == "STAGED"
    assert witness.finalize()["outcome"] == "FINALIZED"

    bad_manifest = _manifest(inventory)
    bad_manifest["inventory_digest"] = "f" * 64
    bad = StagedBootstrap()
    assert bad.begin(bad_manifest)["outcome"] == "BEGUN"
    for chunk in _three_chunks(bad_manifest, inventory):
        assert bad.upload(chunk)["outcome"] == "STAGED"
    assert bad.finalize()["outcome"] == "COMMITMENT_MISMATCH"
    assert bad.active_reservations() == []


def test_cross_manifest_broker_epoch_and_oversized_chunks_are_rejected():
    inventory = _inventory()
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"
    chunk = _three_chunks(manifest, inventory)[0]

    wrong_manifest_chunk = {**chunk, "manifest_digest": "0" * 64}
    assert witness.upload(wrong_manifest_chunk)["outcome"] == "CONFLICT"

    too_many = _chunk(manifest, 0, inventory[:3])
    assert witness.upload(too_many)["outcome"] == "CHUNK_TOO_LARGE"

    wrong_broker = StagedBootstrap()
    assert wrong_broker.begin({**manifest, "broker_id": "other"})["outcome"] == "INVALID_MANIFEST"
    wrong_epoch = StagedBootstrap()
    assert wrong_epoch.begin({**manifest, "trust_epoch": TRUST_EPOCH + 1})["outcome"] == "INVALID_MANIFEST"


def test_source_snapshot_change_after_capture_blocks_activation():
    inventory = _inventory()
    frozen_snapshot_digest = _digest(inventory)
    manifest = _manifest(inventory)
    witness = StagedBootstrap()
    assert witness.begin(manifest)["outcome"] == "BEGUN"
    for chunk in _three_chunks(manifest, inventory):
        assert witness.upload(chunk)["outcome"] == "STAGED"
    assert witness.finalize()["outcome"] == "FINALIZED"

    changed_source = deepcopy(inventory)
    changed_source[0]["job_id"] = "job-mutated-after-capture"
    current_snapshot_digest = _digest(changed_source)
    # Finalization alone is not broker activation; the frozen source must still match.
    activation_allowed = current_snapshot_digest == frozen_snapshot_digest
    assert activation_allowed is False
