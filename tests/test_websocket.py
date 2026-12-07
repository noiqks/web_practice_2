import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api import create_app, message_status_websocket


def test_websocket_returns_final_task_status():
    app = create_app(
        test_mode=True,
        database_url="sqlite:///:memory:",
    )
    client = TestClient(app)

    client_response = client.post(
        "/service/api/v2/submit-client",
        params={"platform": "Windows", "user_agent": "WebSocketTest"},
        headers={
            "Accept-Language": "ru-RU",
            "Content-Type": "text/json",
        },
    )
    client_uid = client_response.json()["uid"]

    message_response = client.post(
        "/service/api/v2/submit-message",
        params={
            "client": client_uid,
            "payload": "examples/input1.txt",
            "tags": "websocket-test",
        },
        headers={
            "Accept-Language": "ru-RU",
            "Content-Type": "text/json",
        },
    )
    message_uid = message_response.json()["uid"]

    with client.websocket_connect(
        f"/service/api/v2/ws/messages/{message_uid}",
        headers={"Accept-Language": "ru-RU"},
    ) as websocket:
        status = websocket.receive_json()

    assert status["message"] == message_uid
    assert status["stage"] == "skipped"
    assert status["failure"] == ""


def test_websocket_handles_disconnect(monkeypatch):
    monkeypatch.setattr(
        "src.api.get_websocket_status",
        lambda store, message_uid: {
            "message": message_uid,
            "stage": "queued",
            "response": "",
            "failure": "",
        },
    )

    websocket = SimpleNamespace(
        headers={"accept-language": "ru-RU"},
        app=SimpleNamespace(state=SimpleNamespace(store=object())),
        accept=AsyncMock(),
        send_json=AsyncMock(side_effect=WebSocketDisconnect()),
        close=AsyncMock(),
    )

    asyncio.run(message_status_websocket(websocket, 1))

    websocket.accept.assert_awaited_once()
    websocket.send_json.assert_awaited_once()
