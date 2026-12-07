import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from src.database import create_database
from src.models import Base
from src.store import SqliteStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLI_PATH = Path(__file__).resolve().parent / "md5_hasher.py"
DATABASE_URL = "sqlite:///md5_tasks.db"
CLI_TIMEOUT_SECONDS = 30
DEFAULT_INTERVAL_SECONDS = 5
MIN_INTERVAL_SECONDS = 0
STAGE_COMPLETED = "completed"
STAGE_FAILED = "failed"


def run_md5_cli(input_path):
    with tempfile.TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "md5-result.txt"
        command = [
            sys.executable,
            str(CLI_PATH),
            str(input_path),
            str(output_path),
        ]

        subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_SECONDS,
            check=True,
        )

        return output_path.read_text(encoding="utf-8").strip()


def process_next_task(store):
    task = store.get_next_queued_task()

    if task is None:
        return False

    message_uid = task["message_uid"]
    output_uid = task["output_uid"]
    payload = task["payload"]

    print(f"Задача {message_uid}: начало обработки", flush=True)

    try:
        result = run_md5_cli(payload)
        stage = STAGE_COMPLETED
        failure = ""
        print(f"Задача {message_uid}: MD5 вычислена", flush=True)
    except (
        OSError,
        subprocess.TimeoutExpired,
        subprocess.CalledProcessError,
    ) as error:
        result = ""
        stage = STAGE_FAILED
        failure = str(error)
        print(f"Задача {message_uid}: ошибка: {failure}", flush=True)

    store.update_message(message_uid, {"stage": stage})
    store.update_output(
        output_uid,
        {
            "response": result,
            "stage": stage,
            "failure": failure,
        },
    )

    print(f"Задача {message_uid}: статус {stage}", flush=True)
    return True


def run_worker(interval, database_url=DATABASE_URL):
    engine, session_factory = create_database(database_url)
    Base.metadata.create_all(engine)
    store = SqliteStore(session_factory)

    print(
        f"Фоновый процесс запущен. Интервал: {interval} сек.",
        flush=True,
    )

    try:
        while True:
            if not process_next_task(store):
                print("Очередь пуста. Ожидание.", flush=True)
                time.sleep(interval)
    except KeyboardInterrupt:
        print("Фоновый процесс остановлен.", flush=True)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="MD5 background task worker")
    parser.add_argument(
        "interval",
        type=int,
        nargs="?",
        default=DEFAULT_INTERVAL_SECONDS,
        help="Интервал проверки очереди в секундах",
    )
    args = parser.parse_args()

    if args.interval <= MIN_INTERVAL_SECONDS:
        parser.error("Интервал должен быть положительным числом")

    run_worker(args.interval)


if __name__ == "__main__":
    main()
