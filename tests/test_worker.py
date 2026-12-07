import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import create_app
from src.database import create_database
from src.models import Base
from src.store import SqliteStore
from src.worker import process_next_task

HTTP_OK = 200

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_INPUT = PROJECT_ROOT / "examples" / "input1.txt"


def create_test_store(tmp_path):
    database_path = tmp_path / "worker.db"
    engine, session_factory = create_database(f"sqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(engine)
    return engine, SqliteStore(session_factory)


def test_worker_processes_queued_task(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("test", "pytest")
        message = store.add_message(
            payload=str(EXAMPLE_INPUT),
            client=client["uid"],
            tags="worker-test",
            stage="queued",
            launched=0,
        )
        output = store.add_output(
            message=message["uid"],
            response="",
            stage="queued",
            failure="",
        )

        assert process_next_task(store) is True

        updated_message = store.get_message(message["uid"])
        updated_output = store.get_outputs(message["uid"], {})[0]
        expected_md5 = hashlib.md5(EXAMPLE_INPUT.read_bytes()).hexdigest()

        assert updated_message["stage"] == "completed"
        assert updated_output["stage"] == "completed"
        assert updated_output["response"] == expected_md5
        assert updated_output["failure"] == ""
        assert updated_output["uid"] == output["uid"]
    finally:
        engine.dispose()


def test_worker_returns_false_when_queue_is_empty(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        assert process_next_task(store) is False
    finally:
        engine.dispose()


def _submit_test_message(client):
    client_response = client.post(
        "/service/api/v2/submit-client",
        params={"platform": "test", "user_agent": "pytest"},
        headers={
            "Content-Type": "text/json",
            "Accept-Language": "ru-RU",
        },
    )
    client_uid = client_response.json()["uid"]

    return client.post(
        "/service/api/v2/submit-message",
        params={
            "client": client_uid,
            "payload": str(EXAMPLE_INPUT),
            "tags": "queue-test",
        },
        headers={
            "Content-Type": "text/json",
            "Accept-Language": "ru-RU",
        },
    )


def test_api_only_queues_task(tmp_path):
    database_path = tmp_path / "api.db"
    app = create_app(
        test_mode=False,
        database_url=f"sqlite:///{database_path.as_posix()}",
    )
    client = TestClient(app)

    try:
        message_response = _submit_test_message(client)

        assert message_response.status_code == HTTP_OK
        message = message_response.json()
        assert message["stage"] == "queued"

        output_response = client.get(
            f"/service/api/v2/collect-output/{message['uid']}",
            headers={"Accept-Language": "ru-RU"},
        )
        output = output_response.json()[0]

        assert output["stage"] == "queued"
        assert output["response"] == ""
    finally:
        app.state.engine.dispose()
