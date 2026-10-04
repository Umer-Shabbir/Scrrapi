"""Engine + session factories for the app DB and geo DB."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings

settings = get_settings()

# Pool sizes are configurable via DB_POOL_SIZE / DB_MAX_OVERFLOW (and
# GEO_DB_POOL_SIZE / GEO_DB_MAX_OVERFLOW) so both API and prefork worker
# processes can be tuned without exhausting Postgres max_connections.
app_engine = create_engine(
    settings.app_db_url,
    pool_pre_ping=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
)
geo_engine = create_engine(
    settings.geo_db_url,
    pool_pre_ping=True,
    pool_size=settings.geo_db_pool_size,
    max_overflow=settings.geo_db_max_overflow,
)

AppSessionLocal = sessionmaker(bind=app_engine, autoflush=False, autocommit=False)
GeoSessionLocal = sessionmaker(bind=geo_engine, autoflush=False, autocommit=False)
