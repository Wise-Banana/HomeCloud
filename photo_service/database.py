from . import config
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, Text, Float, DateTime, event, text
from sqlalchemy.orm import sessionmaker, Session
from typing import Generator

engine = create_engine(
    f"sqlite:///{config.DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _rec):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=10000")
    cur.close()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

metadata = MetaData()

photos = Table(
    "photos",
    metadata,
    Column("hash", Text, primary_key=True),
    Column("original_filename", Text),
    Column("mime_type", Text),
    Column("file_size", Integer),
    Column("uploaded_at", DateTime),
    Column("taken_at", DateTime, nullable=True),
    Column("latitude", Float, nullable=True),
    Column("longitude", Float, nullable=True),
    Column("thumbnail_path", Text, nullable=True),
    Column("status", Text),
    Column("city", Text, nullable=True),
    Column("state", Text, nullable=True),
)

tags = Table(
    "tags",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", Text, nullable=False, unique=True),
)

photo_tags = Table(
    "photo_tags",
    metadata,
    Column("photo_hash", Text, primary_key=True),
    Column("tag_id", Integer, primary_key=True),
)


def _add_location_columns() -> None:
    """Safe migration: add city/state columns to existing photos tables."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(photos)")).fetchall()}
        if "city" not in existing:
            conn.execute(text("ALTER TABLE photos ADD COLUMN city TEXT"))
        if "state" not in existing:
            conn.execute(text("ALTER TABLE photos ADD COLUMN state TEXT"))


def create_tables() -> None:
    metadata.create_all(engine)
    _add_location_columns()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
