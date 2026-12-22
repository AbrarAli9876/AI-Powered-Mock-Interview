
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models.base import Base


# Ensure SQLAlchemy uses PyMySQL
database_url = make_url(settings.DATABASE_URL)

if database_url.drivername in ("mysql", "mysql+mysqldb"):
    database_url = database_url.set(drivername="mysql+pymysql")


# DATABASE ENGINE
engine = create_engine(
    database_url,
    pool_pre_ping=True,
    pool_recycle=300,
    pool_size=5,
    max_overflow=5,
    echo=False,
)


# DATABASE SESSION
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
)


# FASTAPI DATABASE DEPENDENCY
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
