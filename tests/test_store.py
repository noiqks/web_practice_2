from src.database import create_database
from src.models import Base
from src.store import SqliteStore

EXPECTED_SINGLE_RESULT = 1


def create_test_store(tmp_path):
    database_path = tmp_path / "store.db"
    engine, session_factory = create_database(f"sqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(engine)

    return engine, SqliteStore(session_factory)


def test_get_outputs_with_filters(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("test", "pytest")
        message = store.add_message(
            payload="input.txt",
            client=client["uid"],
            tags="store-test",
            stage="queued",
            launched=0,
        )
        store.add_output(
            message=message["uid"],
            response="abc123",
            stage="queued",
            failure="",
            cache_hit=0,
        )

        outputs = store.get_outputs(
            message["uid"],
            {
                "stage": "queued",
                "failure": None,
                "cache_hit": 0,
            },
        )

        assert len(outputs) == EXPECTED_SINGLE_RESULT
        assert outputs[0]["response"] == "abc123"
    finally:
        engine.dispose()


def test_update_missing_output_returns_none(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        result = store.update_output(
            999999,
            {"stage": "completed"},
        )

        assert result is None
    finally:
        engine.dispose()


def test_get_next_queued_task_without_output_returns_none(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("test", "pytest")
        store.add_message(
            payload="input.txt",
            client=client["uid"],
            tags="store-test",
            stage="queued",
            launched=0,
        )

        result = store.get_next_queued_task()

        assert result is None
    finally:
        engine.dispose()


def test_get_clients_with_filters(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        store.add_client("Windows", "pytest")
        store.add_client("Linux", "pytest")

        clients = store.get_clients(
            {
                "platform": "Windows",
                "user_agent": None,
            }
        )

        assert len(clients) == EXPECTED_SINGLE_RESULT
        assert clients[0]["platform"] == "Windows"
    finally:
        engine.dispose()


def test_get_messages_with_filters(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("Windows", "pytest")

        store.add_message(
            payload="first.txt",
            client=client["uid"],
            tags="first",
            stage="queued",
            launched=0,
        )
        store.add_message(
            payload="second.txt",
            client=client["uid"],
            tags="second",
            stage="completed",
            launched=1,
        )

        messages = store.get_messages(
            client["uid"],
            {
                "stage": "queued",
                "tags": None,
            },
        )

        assert len(messages) == EXPECTED_SINGLE_RESULT
        assert messages[0]["payload"] == "first.txt"
    finally:
        engine.dispose()


def test_update_client_changes_values(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("Windows", "pytest")

        updated = store.update_client(
            client["uid"],
            {"platform": "Linux"},
        )

        assert updated is not None
        assert updated["platform"] == "Linux"
        assert updated["user_agent"] == "pytest"
    finally:
        engine.dispose()


def test_get_existing_client_returns_data(tmp_path):
    engine, store = create_test_store(tmp_path)

    try:
        client = store.add_client("Windows", "pytest")

        result = store.get_client(client["uid"])

        assert result is not None
        assert result["uid"] == client["uid"]
        assert result["platform"] == "Windows"
        assert result["user_agent"] == "pytest"
    finally:
        engine.dispose()
