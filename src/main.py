import argparse
import subprocess
import sys

import uvicorn

DEFAULT_INTERVAL_SECONDS = 5
MIN_INTERVAL_SECONDS = 0


def main():
    parser = argparse.ArgumentParser(description="MD5 HTTP API")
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

    worker = subprocess.Popen([sys.executable, "-m", "src.worker", str(args.interval)])

    try:
        uvicorn.run(
            "src.api:app",
            host="127.0.0.1",
            port=8000,
        )
    finally:
        worker.terminate()
        worker.wait()


if __name__ == "__main__":
    main()
