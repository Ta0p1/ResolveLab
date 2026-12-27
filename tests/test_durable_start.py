"""The process is not registered until the supervisor has read its readiness file."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from resolvelab.durable import desk
from resolvelab.durable.episodes import build_episodes


def setup_worker(monkeypatch, tmp_path):
    worker = Mock()
    worker.pid = 42
    db = Mock()
    db.execute.return_value.fetchone.return_value = (42,)
    monkeypatch.setattr(desk, "connect", Mock(return_value=db))
    worker.poll.return_value = None
    launch = Mock(return_value=worker)
    monkeypatch.setattr(desk.subprocess, "Popen", launch)
    manager = desk.DurableDesk(next(iter(build_episodes())), directory=tmp_path)
    return manager, worker, launch


def test_ready_file_locked_during_first_open(tmp_path, monkeypatch):
    manager, worker, launch = setup_worker(monkeypatch, tmp_path)
    read = Path.read_text
    attempts = []

    def flaky(path, *args, **kwargs):
        attempts.append(path)
        if len(attempts) == 1:
            raise PermissionError("sharing violation")
        return read(path, *args, **kwargs)

    desk.ready_file(tmp_path, 1).write_text(json.dumps({"pid": 42, "port": 8123}), encoding="utf8")
    monkeypatch.setattr(Path, "read_text", flaky)
    try:
        assert manager.start(0, "start") == 1
        assert len(attempts) == 2 and manager.urls[0] == "http://127.0.0.1:8123"
        worker.kill.assert_not_called()
        launch.assert_called_once()
    finally:
        launch.call_args.kwargs["stdout"].close()


@pytest.mark.parametrize("error", [PermissionError, FileNotFoundError, json.JSONDecodeError])
def test_failed_start_reaps_unregistered_worker(tmp_path, monkeypatch, error):
    manager, worker, launch = setup_worker(monkeypatch, tmp_path)
    monkeypatch.setattr(desk, "START_TIMEOUT", 0)
    if error is PermissionError:
        read = Path.read_text

        def denied(path, *args, **kwargs):
            if path.suffix == ".json":
                raise PermissionError("access denied")
            return read(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied)
    elif error is json.JSONDecodeError:
        desk.ready_file(tmp_path, 1).write_text("{", encoding="utf8")
    with pytest.raises(RuntimeError, match="failed to start") as exc:
        manager.start(0, "start")
    assert isinstance(exc.value.__cause__, error)
    assert launch.call_args.kwargs["stdout"].closed
    assert not manager.processes
    worker.kill.assert_called_once()
    worker.wait.assert_called_once()


@pytest.mark.parametrize(
    ("pid", "port"),
    [(0, 8123), (-1, 8123), (True, 8123), (42, False), (42, 0), (42, 65536), (42, "8123")],
)
def test_invalid_ready_data_is_never_registered(tmp_path, monkeypatch, pid, port):
    manager, worker, _ = setup_worker(monkeypatch, tmp_path)
    desk.ready_file(tmp_path, 1).write_text(json.dumps(dict(pid=pid, port=port)), encoding="utf8")
    with pytest.raises(RuntimeError, match="failed to start"):
        manager.start(0, "start")
    assert not manager.processes and not manager.urls
    worker.kill.assert_called_once()


def test_wrong_boot_is_reaped_even_with_valid_ready_file(tmp_path, monkeypatch):
    manager, worker, _ = setup_worker(monkeypatch, tmp_path)
    desk.connect.return_value.execute.return_value.fetchone.return_value = (43,)
    desk.ready_file(tmp_path, 1).write_text('{"pid":42,"port":8123}', encoding="utf8")
    with pytest.raises(RuntimeError, match="failed to start"):
        manager.start(0, "start")
    desk.connect.return_value.close.assert_called_once()
    worker.kill.assert_called_once()
    assert not manager.processes and not manager.urls
