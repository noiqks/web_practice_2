import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from src import main as main_module
from src import md5_hasher, worker

EXPECTED_SUCCESS_EXIT_CODE = 0


def test_main_starts_worker_and_stops_it(monkeypatch):
    calls = []

    class FakeWorker:
        def terminate(self):
            calls.append("terminate")

        def wait(self):
            calls.append("wait")

    monkeypatch.setattr(sys, "argv", ["main.py", "3"])
    monkeypatch.setattr(
        main_module.subprocess,
        "Popen",
        lambda *args, **kwargs: FakeWorker(),
    )
    monkeypatch.setattr(
        main_module.uvicorn,
        "run",
        lambda *args, **kwargs: calls.append("server"),
    )

    main_module.main()

    assert calls == ["server", "terminate", "wait"]


def test_main_stops_worker_after_server_error(monkeypatch):
    calls = []

    class FakeWorker:
        def terminate(self):
            calls.append("terminate")

        def wait(self):
            calls.append("wait")

    def fail_server(*args, **kwargs):
        raise RuntimeError("Server error")

    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setattr(
        main_module.subprocess,
        "Popen",
        lambda *args, **kwargs: FakeWorker(),
    )
    monkeypatch.setattr(main_module.uvicorn, "run", fail_server)

    with pytest.raises(RuntimeError, match="Server error"):
        main_module.main()

    assert calls == ["terminate", "wait"]


def test_main_rejects_non_positive_interval(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "0"])

    with pytest.raises(SystemExit):
        main_module.main()


def test_main_module_entry_point(monkeypatch):
    calls = []

    class FakeWorker:
        def terminate(self):
            calls.append("terminate")

        def wait(self):
            calls.append("wait")

    monkeypatch.setattr(sys, "argv", ["main.py", "2"])
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *args, **kwargs: FakeWorker(),
    )
    monkeypatch.setattr(
        main_module.uvicorn,
        "run",
        lambda *args, **kwargs: calls.append("server"),
    )

    path = Path(main_module.__file__)
    runpy.run_path(str(path), run_name="__main__")

    assert calls == ["server", "terminate", "wait"]


def test_calculate_md5_reads_multiple_chunks(tmp_path, monkeypatch):
    input_path = tmp_path / "large.txt"
    content = b"a" * (md5_hasher.CHUNK_SIZE + 10)
    input_path.write_bytes(content)

    expected = md5_hasher.hashlib.md5(content).hexdigest()

    assert md5_hasher.calculate_md5(input_path) == expected


def test_calculate_md5_empty_file(tmp_path):
    input_path = tmp_path / "empty.txt"
    input_path.write_bytes(b"")

    expected = md5_hasher.hashlib.md5(b"").hexdigest()

    assert md5_hasher.calculate_md5(input_path) == expected


def test_md5_main_writes_result(tmp_path, monkeypatch):
    input_path = tmp_path / "input.txt"
    output_path = tmp_path / "result.txt"
    input_path.write_text("test data", encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        ["md5_hasher.py", str(input_path), str(output_path)],
    )

    md5_hasher.main()

    expected = md5_hasher.hashlib.md5(b"test data").hexdigest()
    assert output_path.read_text(encoding="utf-8") == expected + "\n"


def test_md5_main_rejects_missing_file(tmp_path, monkeypatch):
    input_path = tmp_path / "missing.txt"
    output_path = tmp_path / "result.txt"

    monkeypatch.setattr(
        sys,
        "argv",
        ["md5_hasher.py", str(input_path), str(output_path)],
    )

    with pytest.raises(SystemExit):
        md5_hasher.main()


def test_md5_module_entry_point(tmp_path, monkeypatch):
    input_path = tmp_path / "input.txt"
    output_path = tmp_path / "result.txt"
    input_path.write_text("entry point", encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        ["md5_hasher.py", str(input_path), str(output_path)],
    )

    path = Path(md5_hasher.__file__)
    runpy.run_path(str(path), run_name="__main__")

    assert output_path.exists()


def test_run_md5_cli_success(tmp_path):
    input_path = tmp_path / "input.txt"
    input_path.write_text("worker test", encoding="utf-8")

    result = worker.run_md5_cli(input_path)

    expected = md5_hasher.hashlib.md5(b"worker test").hexdigest()
    assert result == expected


def test_run_md5_cli_missing_file(tmp_path):
    input_path = tmp_path / "missing.txt"

    with pytest.raises(subprocess.CalledProcessError):
        worker.run_md5_cli(input_path)


@pytest.mark.parametrize(
    "error",
    [
        OSError("File error"),
        subprocess.TimeoutExpired("command", 1),
        subprocess.CalledProcessError(1, "command"),
    ],
)
def test_process_next_task_handles_cli_errors(monkeypatch, error):
    class FakeStore:
        def __init__(self):
            self.message_updates = []
            self.output_updates = []

        def get_next_queued_task(self):
            return {
                "message_uid": 10,
                "output_uid": 20,
                "payload": "input.txt",
            }

        def update_message(self, uid, values):
            self.message_updates.append((uid, values))

        def update_output(self, uid, values):
            self.output_updates.append((uid, values))

    store = FakeStore()

    def fail_cli(payload):
        raise error

    monkeypatch.setattr(worker, "run_md5_cli", fail_cli)

    assert worker.process_next_task(store) is True
    assert store.message_updates == [(10, {"stage": "failed"})]
    assert store.output_updates == [
        (
            20,
            {
                "response": "",
                "stage": "failed",
                "failure": str(error),
            },
        )
    ]


def test_run_worker_stops_on_keyboard_interrupt(monkeypatch):
    calls = []

    class FakeEngine:
        def dispose(self):
            calls.append("dispose")

    class FakeStore:
        def __init__(self, session_factory):
            calls.append("store")

    monkeypatch.setattr(
        worker,
        "create_database",
        lambda url: (FakeEngine(), "session"),
    )
    monkeypatch.setattr(
        worker.Base.metadata,
        "create_all",
        lambda engine: calls.append("create_all"),
    )
    monkeypatch.setattr(worker, "SqliteStore", FakeStore)

    task_results = iter([True, False])

    monkeypatch.setattr(
        worker,
        "process_next_task",
        lambda store: next(task_results),
    )

    def stop_worker(interval):
        raise KeyboardInterrupt

    monkeypatch.setattr(worker.time, "sleep", stop_worker)

    worker.run_worker(1, "sqlite://")

    assert calls == ["create_all", "store", "dispose"]


def test_worker_main_rejects_non_positive_interval(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["worker.py", "0"])

    with pytest.raises(SystemExit):
        worker.main()


def test_worker_main_starts_worker(monkeypatch):
    calls = []

    monkeypatch.setattr(sys, "argv", ["worker.py", "2"])
    monkeypatch.setattr(
        worker,
        "run_worker",
        lambda interval: calls.append(interval),
    )

    worker.main()

    assert calls == [2]


def test_worker_module_entry_point(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["worker.py", "--help"])

    path = Path(worker.__file__)

    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(path), run_name="__main__")

    assert error.value.code == EXPECTED_SUCCESS_EXIT_CODE
