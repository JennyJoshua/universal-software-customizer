"""Test-only Unix-domain socket broker for the USC Stage 1 prototype.

Accepts validated synthetic metadata only. It never starts Docker, runs commands,
reads source paths, or exports files. Group-access mode requires a private,
broker-owned SQLite state database for durable replay protection.
"""
from __future__ import annotations
import argparse
import errno
import json
import os
import signal
import socket
import sys
import stat
import struct
import threading
from pathlib import Path
from uuid import uuid4
from .runner_protocol import MAX_MESSAGE_BYTES, ProtocolError, authorize_peer, decode_message
from .runner_approval import decode_approval_message, verify_ed25519_approval
from .runner_state import RunnerStateStore

MAX_JOBS = 1000
MAX_REQUESTS = 10000
CONNECTION_TIMEOUT_SECONDS = 2.0


def _read_request(connection):
    chunks = []
    total = 0
    while True:
        chunk = connection.recv(min(4096, MAX_MESSAGE_BYTES + 1 - total))
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_MESSAGE_BYTES:
            raise ProtocolError("Protocol message exceeds the byte limit.")
        chunks.append(chunk)
    return b"".join(chunks)


def _peer_uid(connection):
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        raise ProtocolError("Kernel peer credentials are unavailable on this platform.")
    try:
        raw = connection.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
    except (OSError, struct.error) as exc:
        raise ProtocolError("Could not authenticate local socket peer credentials.") from exc
    return uid


def _send_response(connection, value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_MESSAGE_BYTES:
        payload = b'{"ok":false,"error":"Response exceeds the protocol byte limit."}'
    connection.sendall(payload)


def _decode_broker_message(raw):
    """Accept signed v2 submits and v1 job-management operations only."""
    if isinstance(raw, bytes) and len(raw) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Protocol message exceeds the byte limit.")
    try:
        header = json.loads(raw.decode("utf-8", errors="strict") if isinstance(raw, bytes) else raw)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, RecursionError):
        return decode_message(raw)
    if isinstance(header, dict) and header.get("protocol_version") == "2":
        return decode_approval_message(raw)
    message = decode_message(raw)
    if message["operation"] == "submit":
        raise ProtocolError("Unsigned protocol-v1 submissions are disabled.")
    return message


class LocalRunnerBroker:
    """Single-threaded synthetic broker with a private socket and broker-owned state store."""

    def __init__(self, socket_path, *, submitter_uids=frozenset(), operator_uids=frozenset(), socket_gid=None, state_db_path=None, approval_public_key_path=None):
        self.socket_path = Path(socket_path).expanduser()
        if isinstance(socket_gid, bool) or (socket_gid is not None and (not isinstance(socket_gid, int) or socket_gid <= 0)):
            raise ValueError("socket_gid must be a positive group ID.")
        self.socket_gid = socket_gid
        self._state = RunnerStateStore(state_db_path)
        self.approval_public_key_path = Path(approval_public_key_path).expanduser() if approval_public_key_path is not None else None
        self.submitter_uids = frozenset(submitter_uids)
        self.operator_uids = frozenset(operator_uids)
        self._listener = None
        self._stop = threading.Event()

    def start(self):
        if self._listener is not None:
            raise RuntimeError("Broker is already started.")
        if os.getuid() == 0:
            raise ProtocolError("The local runner broker must not run as root.")
        if self.socket_gid is not None and self._state.db_path is None:
            raise ProtocolError("Group-access broker mode requires a durable runner state database.")
        parent = self.socket_path.parent
        if parent.is_symlink():
            raise ProtocolError("Socket directory must not be a symlink.")
        if self.socket_gid is None:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not parent.is_dir():
            raise ProtocolError("Group-access socket directory must be pre-provisioned by an administrator.")
        parent = parent.resolve(strict=True)
        if self.socket_path.name in {"", ".", ".."}:
            raise ProtocolError("Socket filename is invalid.")
        self.socket_path = parent / self.socket_path.name
        if len(os.fsencode(self.socket_path)) > 100:
            raise ProtocolError("Unix socket path exceeds the supported length.")
        info = parent.stat(follow_symlinks=False)
        directory_mode = stat.S_IMODE(info.st_mode)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ProtocolError("Socket directory must be owned by the broker service UID.")
        if self.socket_gid is None:
            if directory_mode != 0o700:
                raise ProtocolError("Socket directory must be private (0700).")
        elif info.st_gid != self.socket_gid or directory_mode != 0o2710:
            raise ProtocolError("Group socket directory must be broker-owned, setgid, group-traversable only (2710), and use the configured client group.")
        if self.socket_path.is_symlink():
            raise ProtocolError("Socket path must not be a symlink.")
        if self.socket_path.exists():
            existing = self.socket_path.stat(follow_symlinks=False)
            if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                raise ProtocolError("Refusing to replace a non-owned or non-socket path.")
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connect_result = probe.connect_ex(str(self.socket_path))
            finally:
                probe.close()
            if connect_result == 0:
                expected_mode = 0o600 if self.socket_gid is None else 0o660
                wrong_group = self.socket_gid is not None and existing.st_gid != self.socket_gid
                if wrong_group or stat.S_IMODE(existing.st_mode) != expected_mode:
                    raise ProtocolError("A live runner socket has unexpected permissions.")
                raise ProtocolError("A runner broker is already listening on this socket.")
            if connect_result not in {errno.ECONNREFUSED, errno.ENOENT}:
                raise ProtocolError("Could not safely determine whether the existing socket is stale.")
            self.socket_path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.socket_path))
            socket_mode = 0o600 if self.socket_gid is None else 0o660
            os.chmod(self.socket_path, socket_mode)
            socket_info = self.socket_path.stat(follow_symlinks=False)
            wrong_group = self.socket_gid is not None and socket_info.st_gid != self.socket_gid
            if (not stat.S_ISSOCK(socket_info.st_mode) or socket_info.st_uid != os.getuid()
                    or wrong_group or stat.S_IMODE(socket_info.st_mode) != socket_mode):
                raise ProtocolError("Socket permissions or ownership do not match the configured access policy.")
            listener.listen(8)
            listener.settimeout(0.2)
            self._state.start()
        except Exception:
            listener.close()
            self._state.close()
            try:
                self.socket_path.unlink()
            except OSError:
                pass
            raise
        self._listener = listener
        self._stop.clear()

    def serve_forever(self):
        if self._listener is None:
            raise RuntimeError("Broker must be started before serving.")
        while not self._stop.is_set():
            try:
                connection, _address = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                raise
            with connection:
                try:
                    connection.settimeout(CONNECTION_TIMEOUT_SECONDS)
                    uid = _peer_uid(connection)
                    message = _decode_broker_message(_read_request(connection))
                    result = self._dispatch(uid, message)
                    _send_response(connection, {"ok": True, **result})
                except ProtocolError as exc:
                    _send_response(connection, {"ok": False, "error": str(exc)})
                except Exception:
                    _send_response(connection, {"ok": False, "error": "Broker internal error."})

    def _dispatch(self, peer_uid, message):
        operation = message["operation"]
        request_id = message["request_id"]
        if operation == "submit":
            if message.get("protocol_version") != "2":
                raise ProtocolError("Unsigned protocol-v1 submissions are disabled.")
            if self._state.db_path is None:
                raise ProtocolError("Signed submissions require broker-owned durable state.")
            if self.approval_public_key_path is None:
                raise ProtocolError("Signed submissions require a configured trusted approval public key.")
            authorize_peer(
                peer_uid,
                operation=operation,
                submitter_uids=self.submitter_uids,
                operator_uids=self.operator_uids,
            )
            verify_ed25519_approval(
                message,
                public_key_path=self.approval_public_key_path,
                state_directory=self._state.db_path.parent,
                peer_uid=peer_uid,
            )
            job_data = message["job"]
            approval = job_data["approval"]
            with self._state.transaction():
                if self._state.request_seen(request_id):
                    raise ProtocolError("Duplicate request ID.")
                if self._state.job_count() >= MAX_JOBS:
                    raise ProtocolError("Broker job capacity has been reached.")
                if self._state.request_count() >= MAX_REQUESTS:
                    raise ProtocolError("Broker request capacity has been reached.")
                if self._state.approval_seen(approval["approval_id"]):
                    raise ProtocolError("Approval ID has already been submitted.")
                if self._state.nonce_seen(approval["nonce"]):
                    raise ProtocolError("Approval nonce has already been used.")
                job_id = str(uuid4())
                job = {
                    "owner_uid": peer_uid,
                    "state": "queued",
                    "profile_id": job_data["profile_id"],
                    "source_snapshot_sha256": job_data["source_snapshot_sha256"],
                    "approval_id": approval["approval_id"],
                    "release_authorized": False,
                }
                self._state.create_job(job_id, job)
                self._state.record_request(request_id)
                self._state.record_nonce(approval["nonce"])
                return {"job_id": job_id, "state": "queued"}

        with self._state.transaction():
            job_id = message["job_id"]
            job = self._state.get_job(job_id)
            if job is None:
                raise ProtocolError("Unknown job or unauthorized operation.")
            try:
                authorize_peer(peer_uid, operation=operation, job_owner_uid=job["owner_uid"],
                               operator_uids=self.operator_uids)
            except ProtocolError as exc:
                raise ProtocolError("Unknown job or unauthorized operation.") from exc
            if operation == "cancel":
                # Cancellation changes state, so retain durable request replay
                # protection and the existing bounded management-request ledger.
                if self._state.request_seen(request_id):
                    raise ProtocolError("Duplicate request ID.")
                if self._state.request_count() >= MAX_REQUESTS:
                    raise ProtocolError("Broker request capacity has been reached.")
                if job["state"] == "queued":
                    self._state.set_job_state(job_id, "cancelled")
                    job["state"] = "cancelled"
                self._state.record_request(request_id)
                return {"job_id": job_id, "state": job["state"]}
            if operation == "status":
                # Read-only inspection must remain available at ledger capacity.
                # Request IDs are transport correlation values here, not durable
                # idempotency records; no state is changed or ledger row written.
                return {"job_id": job_id, "state": job["state"], "profile_id": job["profile_id"]}
            if operation == "result":
                return {"job_id": job_id, "state": job["state"], "result_available": False}
            raise ProtocolError("Unsupported operation.")

    def request_stop(self):
        """Stop accepting new connections; let any active request finish."""
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass

    def close(self):
        self.request_stop()
        if self._listener is not None:
            self._listener.close()
            self._listener = None
        try:
            info = self.socket_path.stat(follow_symlinks=False)
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                self.socket_path.unlink()
        except FileNotFoundError:
            pass
        finally:
            self._state.close()


def send_local_request(socket_path, message, *, timeout=2.0):
    payload = json.dumps(message, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Protocol message exceeds the byte limit.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(socket_path))
        client.sendall(payload)
        client.shutdown(socket.SHUT_WR)
        chunks = []
        total = 0
        while True:
            chunk = client.recv(min(4096, MAX_MESSAGE_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_MESSAGE_BYTES:
                raise ProtocolError("Broker response exceeds the byte limit.")
            chunks.append(chunk)
    try:
        response = json.loads(b"".join(chunks).decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Broker returned an invalid response.") from exc
    if not isinstance(response, dict) or not isinstance(response.get("ok"), bool):
        raise ProtocolError("Broker response has an invalid structure.")
    return response



def _positive_int(value):
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("value must be a positive integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be a positive integer")
    return parsed


def main(argv=None):
    """Run the synthetic-only local broker as a foreground service process."""
    parser = argparse.ArgumentParser(description="USC synthetic-only local runner broker")
    parser.add_argument("--socket", required=True, help="Unix-domain socket path")
    parser.add_argument("--socket-gid", type=_positive_int, help="Pre-provisioned client group ID")
    parser.add_argument("--state-db", help="Absolute path to the broker-private SQLite state database")
    parser.add_argument("--approval-public-key", help="Absolute path to the trusted Ed25519 approval public key")
    parser.add_argument("--submitter-uid", type=_positive_int, action="append", default=[])
    parser.add_argument("--operator-uid", type=_positive_int, action="append", default=[])
    args = parser.parse_args(argv)

    broker = LocalRunnerBroker(
        args.socket,
        submitter_uids=set(args.submitter_uid),
        operator_uids=set(args.operator_uid),
        socket_gid=args.socket_gid,
        state_db_path=args.state_db,
        approval_public_key_path=args.approval_public_key,
    )

    def _stop_handler(_signum, _frame):
        broker.request_stop()

    signal.signal(signal.SIGTERM, _stop_handler)
    signal.signal(signal.SIGINT, _stop_handler)
    try:
        broker.start()
        broker.serve_forever()
    except (ProtocolError, OSError, ValueError) as exc:
        print(f"usc-runner-broker: {exc}", file=sys.stderr)
        return 1
    finally:
        broker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
