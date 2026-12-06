from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


def create_database(database_url):
    engine_kwargs = {
        "connect_args": {"check_same_thread": False},
    }

    if database_url == "sqlite:///:memory:":
        engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(database_url, **engine_kwargs)
    session_factory = sessionmaker(bind=engine)
    return engine, session_factory


