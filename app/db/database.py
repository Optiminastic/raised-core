from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

UTC_CONNECTION_OPTIONS = {"options": "-c timezone=UTC"}


class Database:
    """Owns the SQLAlchemy engine and hands out sessions. Every connection uses UTC."""

    def __init__(self, url: str) -> None:
        self.engine: Engine = create_engine(
            url, pool_pre_ping=True, connect_args=UTC_CONNECTION_OPTIONS
        )
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self._session_factory()

    def dispose(self) -> None:
        self.engine.dispose()
