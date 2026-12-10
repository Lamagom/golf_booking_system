"""DB 엔진/세션. 접속 URL은 config.resolve_database_url()이 결정합니다 (SQLite ↔ RDS MySQL)."""
import logging

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATA_DIR, mask_url, resolve_database_url, settings

log = logging.getLogger("golf.db")


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    if url.startswith("sqlite"):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(engine, "connect")
        def _sqlite_pragma(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return engine
    # RDS MySQL: 끊긴 연결 자동 감지(pre_ping), RDS 유휴 타임아웃 전에 연결 재생성(recycle)
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800, pool_size=settings.DB_POOL_SIZE, max_overflow=settings.DB_POOL_SIZE * 2,
                         connect_args={"connect_timeout": 10})


DATABASE_URL = resolve_database_url()
engine = _make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
log.info("DB 연결 대상: %s", mask_url(DATABASE_URL))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ping() -> bool:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True
