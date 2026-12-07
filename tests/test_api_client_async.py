import asyncio
import json

import pytest

from src import api_client as api_client_module
from src.api_client import ApiClient

TEST_CLIENT_UID = 7


class FakeResponse:
    def raise_for_status(self):
        return None

    @staticmethod
    def json():
        return {"uid": 42}


class FakeHttpClient:
    def __init__(self, timeout, trust_env=True):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def post(self, url, params, headers):
        assert url.endswith("/service/api/v2/submit-message")
        assert params["client"] == TEST_CLIENT_UID
        assert headers["Accept-Language"] == "ru-RU"
        return FakeResponse()


class FakeWebSocket:
    def __init__(self):
        self.messages = [
            json.dumps({"message": 42, "stage": "queued"}),
            json.dumps(
                {
                    "message": 42,
                    "stage": "completed",
                    "response": "5d41402abc4b2a76b9719d911017c592",
                    "failure": "",
                }
            ),
        ]

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def recv(self):
        return self.messages.pop(0)


def test_async_client_waits_for_websocket_completion(monkeypatch):
    monkeypatch.setattr(
        api_client_module.httpx,
        "AsyncClient",
        FakeHttpClient,
    )
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeWebSocket(),
    )

    api = ApiClient()
    result = asyncio.run(
        api.post_service_api_v2_submit_message_and_wait(
            client=TEST_CLIENT_UID,
            payload="examples/input1.txt",
            tags="async-test",
        )
    )

    assert result == "5d41402abc4b2a76b9719d911017c592"


class FakeStatusWebSocket:
    def __init__(self, status=None, wait_forever=False):
        self.status = status
        self.wait_forever = wait_forever

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def recv(self):
        if self.wait_forever:
            await asyncio.Future()

        return json.dumps(self.status)


def test_validate_filters_rejects_unknown_filter():
    with pytest.raises(TypeError, match="Unknown filters"):
        api_client_module._validate_filters(
            {"unknown": "value"},
            api_client_module.ALLOWED_MESSAGE_FILTERS,
        )


def test_wait_for_message_timeout_before_receiving(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(),
    )

    with pytest.raises(TimeoutError, match="Task 42"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                0,
            )
        )


def test_wait_for_message_timeout_while_receiving(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(
            wait_forever=True,
        ),
    )

    with pytest.raises(TimeoutError, match="Task 42"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                0.01,
            )
        )


def test_wait_for_message_server_error(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(
            {"error": "Message not found"},
        ),
    )

    with pytest.raises(RuntimeError, match="Message not found"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                5,
            )
        )


def test_wait_for_message_failed_status(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(
            {
                "stage": "failed",
                "failure": "Input file not found",
            },
        ),
    )

    with pytest.raises(RuntimeError, match="Input file not found"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                5,
            )
        )


def test_wait_for_message_failed_without_reason(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(
            {
                "stage": "failed",
                "failure": "",
            },
        ),
    )

    with pytest.raises(RuntimeError, match="MD5 task failed"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                5,
            )
        )


def test_wait_for_message_skipped_status(monkeypatch):
    monkeypatch.setattr(
        api_client_module.websockets,
        "connect",
        lambda *args, **kwargs: FakeStatusWebSocket(
            {"stage": "skipped"},
        ),
    )

    with pytest.raises(RuntimeError, match="skipped in test mode"):
        asyncio.run(
            api_client_module._wait_for_message(
                "ws://localhost/test",
                42,
                5,
            )
        )


def test_collect_output_rejects_unknown_filter():
    api = ApiClient()

    with pytest.raises(TypeError, match="Unknown filters"):
        api.get_service_api_v2_collect_output(
            message=42,
            unknown="value",
        )


def test_collect_output_calls_request(monkeypatch):
    api = ApiClient()
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"result": "success"}

    monkeypatch.setattr(api, "_request", fake_request)

    result = api.get_service_api_v2_collect_output(
        message=42,
        stage="completed",
    )

    assert result == {"result": "success"}
    assert calls == [
        (
            "GET",
            "/service/api/v2/collect-output/42",
            {
                "params": {"stage": "completed"},
                "headers": None,
            },
        )
    ]


def test_submit_message_calls_request(monkeypatch):
    api = ApiClient()
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"uid": 42}

    monkeypatch.setattr(api, "_request", fake_request)

    result = api.post_service_api_v2_submit_message(
        client=TEST_CLIENT_UID,
        payload="input.txt",
        tags="test",
    )

    assert result == {"uid": 42}
    assert calls == [
        (
            "POST",
            "/service/api/v2/submit-message",
            {
                "params": {
                    "client": TEST_CLIENT_UID,
                    "payload": "input.txt",
                    "tags": "test",
                },
                "headers": None,
            },
        )
    ]
