"""Application settings, resolved from environment variables.

Nothing here carries a usable default for a secret: `DATABASE_URL` falls back to a local
Postgres and `JWT_SECRET_KEY` to a development-only string, so a real deployment must set both.
"""
import logging
import os

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/lodgezilla"
)
# Hosted Postgres (Neon, Cloud SQL, RDS) hands out plain postgresql:// URLs, which SQLAlchemy
# would read as psycopg2. This app ships psycopg 3, so name that driver.
if DATABASE_URL.startswith(("postgresql://", "postgres://")):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL.split("://", 1)[1]
# Connections each API process keeps open, and how many more it may open under load.
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "10"))

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "dev-only-insecure-secret")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_KEY = os.getenv("REDIS_KEY", "toWorkers")

# Comma-separated list of origins allowed to call the API from a browser.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost,http://localhost:3000,http://lodgezilla.com"
    ).split(",")
    if origin.strip()
]

LOG_LEVEL = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
# Unset LOG_FILE to log to stdout, which is what you want under Kubernetes.
LOG_FILE = os.getenv("LOG_FILE") or None
