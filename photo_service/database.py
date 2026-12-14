from . import config
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, Text, Float, DateTime, Index, event, text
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

persons = Table(
    "persons",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", Text, nullable=True),
    Column("created_at", DateTime, nullable=True),
)

face_embeddings = Table(
    "face_embeddings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("photo_hash", Text, nullable=False),
    Column("embedding", Text, nullable=False),   # JSON array of 128 floats
    Column("bbox_top", Integer, nullable=True),
    Column("bbox_right", Integer, nullable=True),
    Column("bbox_bottom", Integer, nullable=True),
    Column("bbox_left", Integer, nullable=True),
    Column("person_id", Integer, nullable=True),  # FK → persons.id
)

Index("ix_face_embeddings_photo_hash", face_embeddings.c.photo_hash)
Index("ix_face_embeddings_person_id", face_embeddings.c.person_id)

audio_files = Table(
    "audio_files",
    metadata,
    Column("hash", Text, primary_key=True),
    Column("original_filename", Text),
    Column("mime_type", Text),
    Column("size_bytes", Integer),
    Column("category", Text),          # 'music' or 'audiobook'
    Column("title", Text),
    Column("artist", Text, nullable=True),
    Column("album", Text, nullable=True),
    Column("year", Integer, nullable=True),
    Column("track_number", Integer, nullable=True),
    Column("has_cover_art", Integer),   # 1=True, 0=False
    Column("has_chapters", Integer),    # 1=True, 0=False
    Column("uploaded_at", DateTime),
    Column("status", Text),
)

audio_chapters = Table(
    "audio_chapters",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("file_hash", Text, nullable=False),
    Column("chapter_number", Integer),
    Column("title", Text),
    Column("start_ms", Integer),
)

Index("ix_audio_chapters_file_hash", audio_chapters.c.file_hash)


def _add_location_columns() -> None:
    """Safe migration: add city/state columns to existing photos tables."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(photos)")).fetchall()}
        if "city" not in existing:
            conn.execute(text("ALTER TABLE photos ADD COLUMN city TEXT"))
        if "state" not in existing:
            conn.execute(text("ALTER TABLE photos ADD COLUMN state TEXT"))


def _add_faces_tables() -> None:
    """Safe migration: create persons and face_embeddings tables on existing DBs."""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS persons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                created_at DATETIME
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS face_embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                photo_hash TEXT NOT NULL,
                embedding TEXT NOT NULL,
                bbox_top INTEGER,
                bbox_right INTEGER,
                bbox_bottom INTEGER,
                bbox_left INTEGER,
                person_id INTEGER
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_face_embeddings_photo_hash "
            "ON face_embeddings (photo_hash)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_face_embeddings_person_id "
            "ON face_embeddings (person_id)"
        ))


def _add_audio_tables() -> None:
    """Safe migration: create audio_files and audio_chapters tables on existing DBs."""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS audio_files (
                hash TEXT PRIMARY KEY,
                original_filename TEXT,
                mime_type TEXT,
                size_bytes INTEGER,
                category TEXT,
                title TEXT,
                artist TEXT,
                album TEXT,
                year INTEGER,
                track_number INTEGER,
                has_cover_art INTEGER,
                has_chapters INTEGER,
                uploaded_at DATETIME,
                status TEXT
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS audio_chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_hash TEXT NOT NULL,
                chapter_number INTEGER,
                title TEXT,
                start_ms INTEGER
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_audio_chapters_file_hash "
            "ON audio_chapters (file_hash)"
        ))


def create_tables() -> None:
    metadata.create_all(engine)
    _add_location_columns()
    _add_faces_tables()
    _add_audio_tables()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
