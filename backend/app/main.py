from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import app_router
from .config import settings
from .util.utils import configure_logging

configure_logging()

app = FastAPI(title="LodgeZilla API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# A Dallas search returns every free listing (about 6 MB of JSON); gzip makes it about 1.7 MB.
app.add_middleware(GZipMiddleware, minimum_size=1000)

app.include_router(app_router)
