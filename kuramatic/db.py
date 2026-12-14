"""SQLite through SQLAlchemy 2.0; schema changes are Alembic migrations run at startup."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def init_engine(url: str) -> Engine:
    global _engine, _factory
    engine = create_engine(url, connect_args={'check_same_thread': False})

    @event.listens_for(engine, 'connect')
    def _pragmas(conn, _record):          # noqa: ANN001
        cur = conn.cursor()
        cur.execute('PRAGMA foreign_keys = ON')
        cur.execute('PRAGMA journal_mode = WAL')
        cur.execute('PRAGMA busy_timeout = 5000')
        cur.execute('PRAGMA synchronous = NORMAL')
        cur.close()

    _engine, _factory = engine, sessionmaker(engine, expire_on_commit=False)
    return engine


def engine() -> Engine:
    assert _engine is not None, 'database not initialised'
    return _engine


def get_db() -> Iterator[Session]:
    assert _factory is not None, 'database not initialised'
    with _factory() as session:
        yield session


def migrate(url: str) -> None:
    """Bring the database to the latest schema (creates it on first start)."""
    from alembic import command
    from alembic.config import Config

    here = Path(__file__).parent
    cfg = Config()
    cfg.set_main_option('script_location', str(here / 'migrations'))
    cfg.set_main_option('sqlalchemy.url', url)
    command.upgrade(cfg, 'head')
