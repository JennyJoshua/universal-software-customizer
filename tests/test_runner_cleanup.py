from __future__ import annotations

import subprocess

import pytest

from customizer.build_runner import _cleanup_labelled_containers, _cleanup_output_volume


def test_output_volume_cleanup_confirms_success(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout="usc-output-fixture", stderr="")

    monkeypatch.setattr("customizer.build_runner.subprocess.run", fake_run)

    assert _cleanup_output_volume("/usr/bin/docker", "usc-output-fixture") is True
    assert calls[0][0] == ["/usr/bin/docker", "volume", "rm", "-f", "usc-output-fixture"]
    assert calls[0][1]["timeout"] == 15


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CompletedProcess([], 1, stdout="", stderr="daemon refused removal"),
        OSError("docker executable unavailable"),
        subprocess.TimeoutExpired(["docker", "volume", "rm"], 15),
    ],
)
def test_output_volume_cleanup_fails_closed(monkeypatch, failure):
    def fake_run(argv, **kwargs):
        if isinstance(failure, BaseException):
            raise failure
        return failure

    monkeypatch.setattr("customizer.build_runner.subprocess.run", fake_run)

    assert _cleanup_output_volume("/usr/bin/docker", "usc-output-fixture") is False


def test_labelled_container_cleanup_removes_each_exact_run_container(monkeypatch):
    calls = []
    listings = iter(["container-a\ncontainer-b\n", ""])

    def fake_run(argv, **kwargs):
        calls.append(argv)
        if argv[1:3] == ["ps", "-aq"]:
            return subprocess.CompletedProcess(argv, 0, stdout=next(listings), stderr="")
        if argv[1:3] == ["rm", "-f"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {argv}")

    monkeypatch.setattr("customizer.build_runner.subprocess.run", fake_run)

    assert _cleanup_labelled_containers(
        "/usr/bin/docker", "com.usc.build-run=fixture-run"
    ) is True
    assert calls == [
        ["/usr/bin/docker", "ps", "-aq", "--filter", "label=com.usc.build-run=fixture-run"],
        ["/usr/bin/docker", "rm", "-f", "container-a"],
        ["/usr/bin/docker", "rm", "-f", "container-b"],
        ["/usr/bin/docker", "ps", "-aq", "--filter", "label=com.usc.build-run=fixture-run"],
    ]


@pytest.mark.parametrize("failure", ["list", "remove", "timeout", "leftover"])
def test_labelled_container_cleanup_fails_closed(monkeypatch, failure):
    calls = {"list": 0}

    def fake_run(argv, **kwargs):
        if argv[1:3] == ["ps", "-aq"]:
            calls["list"] += 1
            if failure == "list":
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="daemon error")
            if failure == "timeout":
                raise subprocess.TimeoutExpired(argv, 10)
            if failure == "leftover" and calls["list"] == 2:
                return subprocess.CompletedProcess(argv, 0, stdout="container-remains\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="container-fixture\n", stderr="")
        if argv[1:3] == ["rm", "-f"]:
            if failure == "remove":
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="remove failed")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {argv}")

    monkeypatch.setattr("customizer.build_runner.subprocess.run", fake_run)

    assert _cleanup_labelled_containers(
        "/usr/bin/docker", "com.usc.build-run=fixture-run"
    ) is False
