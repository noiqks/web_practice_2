import asyncio
import hashlib
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src import api as api_module
from src.api import create_app
from src.api_client import ApiClient
from src.database import create_database
from src.models import Base
from src.store import SqliteStore
from src.worker import process_next_task

HTTP_OK = 200
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_NOT_ACCEPTABLE = 406
HTTP_UNSUPPORTED_MEDIA_TYPE = 415

WEBSOCKET_CLOSE_NOT_FOUND = 4404
WEBSOCKET_CLOSE_POLICY_VIOLATION = 1008

EXPECTED_SINGLE_RESULT = 1
EXPECTED_STATUS_CALLS = 3

TEST_HEADERS = {
    "Accept-Language": "ru-RU",
    "Content-Type": "text/json",
}
POLL_INTERVAL = 0.02
SERVER_START_TIMEOUT = 5
ASYNC_TIMEOUT = 15


def _wait_for_server(server):
    deadline = time.monotonic() + SERVER_START_TIMEOUT
    while not server.started and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL)
    if not server.started:
        raise RuntimeError("Test API server did not start")


def _start_server(app):
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.bind(("127.0.0.1", 0))
    server_socket.listen()
    port = server_socket.getsockname()[1]
    config = uvicorn.Config(
        app,
        log_level="debug",
        access_log=True,
        lifespan="off",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [server_socket]},
        daemon=True,
    )
    thread.start()
    _wait_for_server(server)
    return server, thread, f"http://127.0.0.1:{port}"


def _start_worker(store, stop_event):
    def run():
        while not stop_event.is_set():
            if not process_next_task(store):
                stop_event.wait(POLL_INTERVAL)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _create_client(api):
    response = api.post_service_api_v2_submit_client(
        platform="Windows",
        user_agent="IntegrationTest",
    )
    assert response.status_code == HTTP_OK
    return response.json()["uid"]


@pytest.fixture
def running_api(tmp_path):
    database_path = tmp_path / "integration.db"
    database_url = f"sqlite:///{database_path.as_posix()}"
    app = create_app(test_mode=False, database_url=database_url)
    engine, session_factory = create_database(database_url)
    Base.metadata.create_all(engine)
    store = SqliteStore(session_factory)
    stop_event = threading.Event()
    server, server_thread, base_url = _start_server(app)
    worker_thread = _start_worker(store, stop_event)

    yield app, store, base_url

    stop_event.set()
    worker_thread.join(timeout=SERVER_START_TIMEOUT)
    server.should_exit = True
    server_thread.join(timeout=SERVER_START_TIMEOUT)
    app.state.engine.dispose()
    engine.dispose()


def test_async_client_completes_real_md5_task(tmp_path, running_api):
    _, store, base_url = running_api
    input_path = tmp_path / "payload.txt"
    input_path.write_text("integration test", encoding="utf-8")
    expected = hashlib.md5(input_path.read_bytes()).hexdigest()
    api = ApiClient(base_url=base_url)
    client_uid = _create_client(api)

    result = asyncio.run(
        api.post_service_api_v2_submit_message_and_wait(
            client=client_uid,
            payload=str(input_path),
            tags="integration-test",
            timeout=ASYNC_TIMEOUT,
        )
    )

    assert result == expected
    messages = store.get_messages(client_uid, {})
    assert len(messages) == EXPECTED_SINGLE_RESULT
    assert messages[0]["stage"] == "completed"
    outputs = store.get_outputs(messages[0]["uid"], {})
    assert outputs[0]["response"] == expected
    assert outputs[0]["stage"] == "completed"


def test_http_api_rejects_invalid_headers(tmp_path):
    app = create_app(
        test_mode=True,
        database_url=f"sqlite:///{(tmp_path / 'headers.db').as_posix()}",
    )

    with TestClient(app) as client:
        response = client.post(
            "/service/api/v2/submit-client",
            params={"platform": "Windows", "user_agent": "test"},
        )
        assert response.status_code == HTTP_UNSUPPORTED_MEDIA_TYPE

        response = client.get("/service/api/v2/collect-client")
        assert response.status_code == HTTP_NOT_ACCEPTABLE

        response = client.get(
            "/service/api/v2/collect-client",
            headers={"Accept-Language": "en-US"},
        )
        assert response.status_code == HTTP_NOT_ACCEPTABLE

    app.state.engine.dispose()


def test_websocket_reports_missing_message(tmp_path):
    app = create_app(
        test_mode=True,
        database_url=f"sqlite:///{(tmp_path / 'missing.db').as_posix()}",
    )

    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/service/api/v2/ws/messages/999999",
            headers={"Accept-Language": "ru-RU"},
        ) as websocket,
    ):
        response = websocket.receive_json()
        assert response["error"] == "Message not found"
        with pytest.raises(WebSocketDisconnect) as error:
            websocket.receive_json()
        assert error.value.code == WEBSOCKET_CLOSE_NOT_FOUND

    app.state.engine.dispose()


def test_websocket_rejects_wrong_language(tmp_path):
    app = create_app(
        test_mode=True,
        database_url=f"sqlite:///{(tmp_path / 'language.db').as_posix()}",
    )

    with (
        TestClient(app) as client,
        pytest.raises(WebSocketDisconnect) as error,
        client.websocket_connect(
            "/service/api/v2/ws/messages/1",
            headers={"Accept-Language": "en-US"},
        ),
    ):
        pass

    assert error.value.code == WEBSOCKET_CLOSE_POLICY_VIOLATION

    app.state.engine.dispose()


@pytest.fixture
def test_api(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'api-tests.db').as_posix()}"
    app = create_app(
        test_mode=True,
        database_url=database_url,
    )

    yield app

    app.state.engine.dispose()


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"\xff",
    ],
)
def test_adjust_client_rejects_invalid_json(test_api, body):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-client/1",
            headers=TEST_HEADERS,
            content=body,
        )

    assert response.status_code == HTTP_BAD_REQUEST
    assert response.json()["detail"] == "Invalid JSON body"


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b'"text"',
        b"123",
    ],
)
def test_adjust_client_rejects_non_object_json(test_api, body):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-client/1",
            headers=TEST_HEADERS,
            content=body,
        )

    assert response.status_code == HTTP_BAD_REQUEST
    assert response.json()["detail"] == "JSON body must be an object"


@pytest.mark.parametrize(
    ("body", "expected_detail"),
    [
        (
            {"unknown": "value"},
            "Unsupported client field",
        ),
        (
            {"created": "not-an-integer"},
            "created must be an integer",
        ),
        (
            {"platform": 123},
            "platform must be a string",
        ),
    ],
)
def test_adjust_client_rejects_invalid_fields(
    test_api,
    body,
    expected_detail,
):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-client/1",
            headers=TEST_HEADERS,
            json=body,
        )

    assert response.status_code == HTTP_BAD_REQUEST
    assert response.json()["detail"] == expected_detail


@pytest.mark.parametrize(
    ("body", "expected_detail"),
    [
        (
            {"unknown": "value"},
            "Unsupported message field",
        ),
        (
            {"launched": "not-an-integer"},
            "launched must be an integer",
        ),
        (
            {"payload": 123},
            "payload must be a string",
        ),
    ],
)
def test_adjust_message_rejects_invalid_fields(
    test_api,
    body,
    expected_detail,
):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-message/1",
            headers=TEST_HEADERS,
            json=body,
        )

    assert response.status_code == HTTP_BAD_REQUEST
    assert response.json()["detail"] == expected_detail


def test_custom_openapi_schema(test_api):
    first_schema = test_api.openapi()
    second_schema = test_api.openapi()

    assert first_schema is second_schema

    client_schema = first_schema["paths"]["/service/api/v2/adjust-client/{uid}"]["put"]

    message_schema = first_schema["paths"]["/service/api/v2/adjust-message/{uid}"][
        "put"
    ]

    assert client_schema["requestBody"]["required"] is True
    assert "text/json" in client_schema["requestBody"]["content"]

    assert message_schema["requestBody"]["required"] is True
    assert "text/json" in message_schema["requestBody"]["content"]


def test_custom_docs_page(test_api):
    with TestClient(test_api) as client:
        response = client.get("/docs")

    assert response.status_code == HTTP_OK
    assert "SwaggerUIBundle" in response.text


def test_adjust_client_accepts_integer_created(test_api):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-client/1",
            headers=TEST_HEADERS,
            json={"created": 123},
        )

    assert response.status_code == HTTP_NOT_FOUND


def test_adjust_message_accepts_integer_launched(test_api):
    with TestClient(test_api) as client:
        response = client.put(
            "/service/api/v2/adjust-message/1",
            headers=TEST_HEADERS,
            json={"launched": 123},
        )

    assert response.status_code == HTTP_NOT_FOUND


def _create_websocket_test_app(tmp_path, database_name):
    database_url = f"sqlite:///{(tmp_path / database_name).as_posix()}"
    return create_app(
        test_mode=True,
        database_url=database_url,
    )


def _get_websocket_test_statuses():
    return [
        {
            "message": 1,
            "stage": "queued",
            "response": "",
            "failure": "",
        },
        {
            "message": 1,
            "stage": "queued",
            "response": "",
            "failure": "",
        },
        {
            "message": 1,
            "stage": "completed",
            "response": "test-result",
            "failure": "",
        },
    ]


def _receive_websocket_statuses(app):
    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/service/api/v2/ws/messages/1",
            headers={"Accept-Language": "ru-RU"},
        ) as websocket,
    ):
        first_status = websocket.receive_json()
        second_status = websocket.receive_json()

    assert first_status["stage"] == "queued"
    assert second_status["stage"] == "completed"


def test_websocket_does_not_repeat_unchanged_status(
    tmp_path,
    monkeypatch,
):
    app = _create_websocket_test_app(tmp_path, "websocket-repeat.db")
    statuses = _get_websocket_test_statuses()
    calls = []

    def fake_get_websocket_status(store, message_uid):
        calls.append(message_uid)
        return statuses.pop(0)

    monkeypatch.setattr(
        api_module,
        "get_websocket_status",
        fake_get_websocket_status,
    )

    try:
        _receive_websocket_statuses(app)
        assert len(calls) == EXPECTED_STATUS_CALLS
    finally:
        app.state.engine.dispose()


def _submit_websocket_test_message(client):
    client_response = client.post(
        "/service/api/v2/submit-client",
        headers=TEST_HEADERS,
        params={
            "platform": "Windows",
            "user_agent": "WebSocketTest",
        },
    )
    client_uid = client_response.json()["uid"]

    message_response = client.post(
        "/service/api/v2/submit-message",
        headers=TEST_HEADERS,
        params={
            "client": client_uid,
            "payload": "test",
        },
    )
    return message_response.json()["uid"]


def _check_websocket_disconnect(app):
    with TestClient(app) as client:
        message_uid = _submit_websocket_test_message(client)

        with client.websocket_connect(
            f"/service/api/v2/ws/messages/{message_uid}",
            headers={"Accept-Language": "ru-RU"},
        ) as websocket:
            status = websocket.receive_json()

    assert status["stage"] == "skipped"


def test_websocket_handles_disconnect(tmp_path, monkeypatch):
    app = _create_websocket_test_app(
        tmp_path,
        "websocket-disconnect.db",
    )

    async def fake_sleep(interval):
        raise WebSocketDisconnect()

    monkeypatch.setattr(api_module.asyncio, "sleep", fake_sleep)

    try:
        _check_websocket_disconnect(app)
    finally:
        app.state.engine.dispose()


def test_adjust_message_updates_existing_message(test_api):
    with TestClient(test_api) as client:
        client_response = client.post(
            "/service/api/v2/submit-client",
            headers=TEST_HEADERS,
            params={
                "platform": "Windows",
                "user_agent": "IntegrationTest",
            },
        )
        client_uid = client_response.json()["uid"]

        message_response = client.post(
            "/service/api/v2/submit-message",
            headers=TEST_HEADERS,
            params={
                "client": client_uid,
                "payload": "input.txt",
                "tags": "before",
            },
        )
        message_uid = message_response.json()["uid"]

        response = client.put(
            f"/service/api/v2/adjust-message/{message_uid}",
            headers=TEST_HEADERS,
            json={"tags": "after"},
        )

    assert response.status_code == HTTP_OK
    assert response.json()["tags"] == "after"


def test_adjust_client_updates_existing_client(test_api):
    with TestClient(test_api) as client:
        client_response = client.post(
            "/service/api/v2/submit-client",
            headers=TEST_HEADERS,
            params={
                "platform": "Windows",
                "user_agent": "IntegrationTest",
            },
        )
        client_uid = client_response.json()["uid"]

        response = client.put(
            f"/service/api/v2/adjust-client/{client_uid}",
            headers=TEST_HEADERS,
            json={"platform": "Linux"},
        )

    assert response.status_code == HTTP_OK
    assert response.json()["platform"] == "Linux"
    assert response.json()["user_agent"] == "IntegrationTest"


def test_submit_message_rejects_missing_client(test_api):
    with TestClient(test_api) as client:
        response = client.post(
            "/service/api/v2/submit-message",
            headers=TEST_HEADERS,
            params={
                "client": 999999,
                "payload": "input.txt",
                "tags": "test",
            },
        )

    assert response.status_code == HTTP_NOT_FOUND
    assert response.json()["detail"] == "Client not found"
