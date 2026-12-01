# USC Stage 1 — local Unix-socket broker prototype

**Status:** test-only local IPC prototype  
**Scope:** synthetic metadata only; no build execution. Signed submissions require broker-private durable SQLite state and a configured trusted Ed25519 public key. In-memory mode is limited to local lifecycle/protocol tests and rejects signed submissions.

## Local test deployment

The prototype broker:
- Listens on one Unix-domain stream socket.
- Default development mode requires a current-user-owned socket directory with no group/other permissions (0700) and creates a socket with mode 0600.
- Optional group mode requires an administrator-preprovisioned directory owned by the broker UID and configured client group with mode 2710 (setgid, owner rwx, group traverse only); it creates a socket with mode 0660. The broker never creates or loosens this shared directory.
- Both modes refuse to unlink a live socket and remove only an owned stale socket after a failed connection probe.
- Rejects root execution, bounds Unix socket path length, applies a per-connection timeout, and caps the in-memory registry at 1,000 jobs / 10,000 requests.
- Uses Linux kernel peer credentials (`SO_PEERCRED`) to obtain the connecting UID. If the platform cannot provide peer credentials, the request fails closed.
- Applies separate submitter and operator UID allowlists. Status, cancel, and result operations are checked against the job owner's UID or an operator UID for every request. Group membership permits connecting only; kernel-reported UID authorization remains mandatory.
- Accepts protocol-v2 signed submissions only, validated by `customizer.runner_approval`; protocol-v1 status/cancel/result requests remain supported, but unsigned protocol-v1 submissions are rejected.
- Signed submissions require a configured trusted Ed25519 public key, a broker-private durable SQLite state database, an allowlisted kernel-authenticated peer UID, and a valid signature bound to the exact source/profile/image/policy fields.
- The broker verifies Ed25519 signatures with the fixed root-owned `/usr/bin/openssl` executable; it does not accept caller-selected commands or executables.
- Signature verification happens before the database write transaction. Job creation and the request-ID, approval-ID, and nonce replay records are then written atomically in one SQLite transaction; any replay or ledger failure rejects the job.
- Default private development mode may use in-memory state for lifecycle/protocol tests, but signed submissions are rejected without durable state. Accepted signed submissions require a SQLite database in a service-owned 0700 directory; the database is service-owned mode 0600.
- SQLite uses explicit transactions, unique approval-ID and request-ID constraints, a unique nonce replay ledger (schema v2), full synchronous commits, a rollback journal, and a startup integrity check. Job status and all replay IDs survive normal restarts. Schema v1 databases are rejected; this prototype requires an explicit state reset rather than silently migrating older state.
- The ephemeral CI test kills the broker process after a committed job, restarts it against the same database, verifies stale-socket recovery, checks the job state, and confirms request/approval replays remain rejected.
- Exposes status/cancel/result metadata only. It does not return artifacts.

## Service identity and permissions — important deployment limitation

The default local test mode runs as the current user with a 0700 directory / 0600 socket. The optional group mode supports a distinct runner UID and client group only when an administrator has provisioned the directory with the exact 2710 ownership/mode policy. The broker checks the connecting UID with kernel peer credentials; group membership alone never authorizes an operation.

CI includes an ephemeral Linux integration test that creates temporary runner, client, unauthorized-client, and approval-authority accounts. It starts the broker as the runner UID, verifies that the client can connect through the group socket but cannot list the socket directory or read the SQLite state database, and confirms that an unapproved UID in the same group is denied. The approval authority signs synthetic requests with a separate private key that runner, client, and unauthorized identities cannot read; only the public key is installed for broker verification. It also verifies that runner/client/approver accounts are not members of the Docker group and cannot read a Docker socket when one is present. These accounts and keys are removed after the test.

This is a test of the proposed OS permission boundary, not a persistent installation or production service. A future service deployment must still provision and manage its own identities. Before such a deployment, define and test:
- A dedicated runner service UID with no interactive login and no membership in unrelated groups.
- A dedicated client/control-plane group and explicit UID allowlists.
- A socket directory provisioned by an administrator with mode 2710, owned by the runner UID and client group; the client can traverse but cannot list or modify the directory.
- A socket mode/group policy of 0660 consistent with the actual OS account/group layout; explicit UID allowlists remain the authorization control.
- Separate runner-private state/workspace directories that are not traversable by the control-plane identity.
- Service startup ordering, stale-socket handling, restart behavior, graceful shutdown, audit logging, and cleanup ownership.
- Explicit proof that the control-plane UID cannot read real runner keys/replay state or access the Docker socket in the intended deployment.

The ephemeral CI test proves the fixture-level boundary only. It does not provision permanent users/groups or install a system service. Host root and administrators remain trusted.

## Security and functional limitations

- In-memory private development mode loses jobs and replay IDs on restart.
- SQLite corruption is rejected at startup, and an injected failure between job creation and replay-ledger insertion is tested for transaction rollback. A subprocess test also terminates abruptly during an uncommitted transaction after dirty-page pressure; reopening recovers without partial job/replay records (PR #103; CI #377 passed).
- Simulated database page exhaustion verifies full transaction rollback, and SQLite online backup/restore preserves job and replay ledgers (PR #103; CI #377 passed). These tests do not prove host power-loss durability, storage-device reliability, or fsync behavior.
- Actual host power-loss, storage-device failure, and fsync-error injection remain untested.
- The approval/request/nonce replay ledgers have no automatic expiry or background janitor. They persist across broker restart and backup/restore; no safe compaction or reset lifecycle is defined. Do not expire replay records without a reviewed replay-risk and retention policy.
- PR #109 adds fail-closed tests for Docker output-volume and exact-run labelled-container cleanup failures using mocked Docker responses. This does not induce real daemon failures and does not add Docker cleanup to the metadata-only broker.
- PR #110 adds bounded synthetic broker stress (120 sequential status requests plus request-capacity rejection). It is not long-duration host stress.
- A valid Ed25519 signature proves that the configured approval key signed the canonical job-bound payload. It does not prove that a human personally approved the job; authentication, review UI, and consent capture are outside this prototype.
- A queued job is only a synthetic record. No process is started, no Docker daemon is contacted, no source path is opened, and no artifact is produced.
- Cancellation only changes the synthetic queued state.
- Result lookup reports `result_available: false`.
- No source upload, VM orchestration, cross-host transport, or customer repository is supported.
- The current service is single-threaded and intended only for local tests.

## Stage 1 next gates

1. Keep actual host power-loss, storage-device, and fsync-error testing as separate environment-dependent validation gates. Define a replay-ledger retention/compaction policy before implementing expiry; automatic expiry is not present. Docker-runner cleanup failure tests are mocked (PR #109), and broker request stress is bounded (PR #110), not long-duration host stress.
2. The administrator-run UID/group provisioning, systemd example, and host-provisioning runbook are documented. Validate them only on a separately approved dedicated host; no permanent service accounts or units have been installed.
3. Deterministic bounded-input protocol fuzzing is merged (PR #102; CI #375 passed). Independent review of approval-authority identity, private-key custody, and authenticated human-consent capture remains outstanding.
4. Keep Docker and the existing build runner disconnected until the independent service identity and approval model have been reviewed.
