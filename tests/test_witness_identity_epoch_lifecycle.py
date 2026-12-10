"""Synthetic-only tests for broker identity and trust-epoch lifecycle governance."""
from __future__ import annotations

import re


class EnrollmentRegistry:
    """Test-local registry; credentials and fingerprints are fixture strings only."""

    def __init__(self):
        self.brokers = {}
        self.credentials = {}

    @staticmethod
    def _valid_fingerprint(value):
        return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

    def enroll(self, *, broker_id, credential_id, approval_key_fingerprint):
        if not all(isinstance(value, str) and value for value in (broker_id, credential_id)):
            return "INVALID"
        if not self._valid_fingerprint(approval_key_fingerprint):
            return "INVALID"
        if broker_id in self.brokers or credential_id in self.credentials:
            return "CONFLICT"
        self.brokers[broker_id] = {
            "trust_epoch": 1,
            "approval_key_fingerprint": approval_key_fingerprint,
            "used_approval_key_fingerprints": {approval_key_fingerprint},
            "credential_id": credential_id,
            "status": "ACTIVE",
            "revoked_credentials": set(),
        }
        self.credentials[credential_id] = broker_id
        return "ENROLLED"

    def authorize(self, *, broker_id, credential_id, trust_epoch, approval_key_fingerprint):
        broker = self.brokers.get(broker_id)
        if broker is None or broker["status"] != "ACTIVE":
            return "UNAUTHORIZED"
        if self.credentials.get(credential_id) != broker_id:
            return "UNAUTHORIZED"
        if credential_id != broker["credential_id"]:
            return "UNAUTHORIZED"
        if trust_epoch != broker["trust_epoch"]:
            return "UNAUTHORIZED"
        if approval_key_fingerprint != broker["approval_key_fingerprint"]:
            return "UNAUTHORIZED"
        return "AUTHORIZED"

    def rotate_approval_key(self, *, broker_id, new_fingerprint):
        broker = self.brokers.get(broker_id)
        if broker is None or broker["status"] != "ACTIVE":
            return "UNAUTHORIZED"
        if not self._valid_fingerprint(new_fingerprint):
            return "INVALID"
        if new_fingerprint in broker["used_approval_key_fingerprints"]:
            return "CONFLICT"
        # The epoch and key binding advance together as one fixture transition.
        broker["trust_epoch"] += 1
        broker["approval_key_fingerprint"] = new_fingerprint
        broker["used_approval_key_fingerprints"].add(new_fingerprint)
        return broker["trust_epoch"]

    def suspend(self, broker_id):
        broker = self.brokers.get(broker_id)
        if broker is None:
            return "NOT_FOUND"
        broker["status"] = "SUSPENDED"
        return "SUSPENDED"

    def revoke_credential(self, *, broker_id, credential_id):
        broker = self.brokers.get(broker_id)
        if broker is None or broker["credential_id"] != credential_id:
            return "UNAUTHORIZED"
        broker["revoked_credentials"].add(credential_id)
        self.credentials.pop(credential_id, None)
        broker["status"] = "QUARANTINED"
        return "REVOKED"

    def recover_credential(self, *, broker_id, old_credential_id, new_credential_id,
                           identity_reproved):
        broker = self.brokers.get(broker_id)
        if broker is None or not identity_reproved:
            return "UNAUTHORIZED"
        if old_credential_id not in broker["revoked_credentials"]:
            return "OLD_CREDENTIAL_NOT_REVOKED"
        if new_credential_id in self.credentials or not new_credential_id:
            return "CONFLICT"
        self.credentials[new_credential_id] = broker_id
        broker["credential_id"] = new_credential_id
        broker["status"] = "ACTIVE"
        return "RECOVERED"


def _enrolled_registry():
    registry = EnrollmentRegistry()
    assert registry.enroll(
        broker_id="broker-A",
        credential_id="credential-A",
        approval_key_fingerprint="a" * 64,
    ) == "ENROLLED"
    return registry


def test_enrollment_binds_one_broker_credential_key_and_positive_initial_epoch():
    registry = _enrolled_registry()
    broker = registry.brokers["broker-A"]
    assert broker["trust_epoch"] == 1
    assert broker["status"] == "ACTIVE"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "AUTHORIZED"


def test_clone_or_duplicate_identity_and_credential_reuse_are_rejected():
    registry = _enrolled_registry()
    assert registry.enroll(
        broker_id="broker-A",
        credential_id="credential-clone",
        approval_key_fingerprint="b" * 64,
    ) == "CONFLICT"
    assert registry.enroll(
        broker_id="broker-B",
        credential_id="credential-A",
        approval_key_fingerprint="b" * 64,
    ) == "CONFLICT"
    assert len(registry.brokers) == 1


def test_approval_key_rotation_advances_epoch_atomically_and_rejects_old_tuple():
    registry = _enrolled_registry()
    assert registry.rotate_approval_key(
        broker_id="broker-A", new_fingerprint="b" * 64
    ) == 2

    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "UNAUTHORIZED"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=2,
        approval_key_fingerprint="a" * 64,
    ) == "UNAUTHORIZED"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=2,
        approval_key_fingerprint="b" * 64,
    ) == "AUTHORIZED"


def test_retired_approval_key_fingerprint_cannot_be_reactivated():
    registry = _enrolled_registry()
    assert registry.rotate_approval_key(
        broker_id="broker-A", new_fingerprint="b" * 64
    ) == 2
    assert registry.rotate_approval_key(
        broker_id="broker-A", new_fingerprint="a" * 64
    ) == "CONFLICT"

    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "UNAUTHORIZED"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=2,
        approval_key_fingerprint="b" * 64,
    ) == "AUTHORIZED"


def test_suspension_and_revocation_block_claim_authorization():
    registry = _enrolled_registry()
    assert registry.suspend("broker-A") == "SUSPENDED"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "UNAUTHORIZED"


def test_lost_credential_recovery_requires_revocation_and_identity_reproof():
    registry = _enrolled_registry()
    assert registry.recover_credential(
        broker_id="broker-A",
        old_credential_id="credential-A",
        new_credential_id="credential-B",
        identity_reproved=True,
    ) == "OLD_CREDENTIAL_NOT_REVOKED"
    assert registry.revoke_credential(
        broker_id="broker-A", credential_id="credential-A"
    ) == "REVOKED"
    assert registry.recover_credential(
        broker_id="broker-A",
        old_credential_id="credential-A",
        new_credential_id="credential-B",
        identity_reproved=False,
    ) == "UNAUTHORIZED"
    assert registry.recover_credential(
        broker_id="broker-A",
        old_credential_id="credential-A",
        new_credential_id="credential-B",
        identity_reproved=True,
    ) == "RECOVERED"

    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-A",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "UNAUTHORIZED"
    assert registry.authorize(
        broker_id="broker-A",
        credential_id="credential-B",
        trust_epoch=1,
        approval_key_fingerprint="a" * 64,
    ) == "AUTHORIZED"
