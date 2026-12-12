from fastapi import FastAPI

from catalyflow import __version__
from catalyflow.api import system


def create_app() -> FastAPI:
    app = FastAPI(title="CatalyFlow", version=__version__)
    app.include_router(system.router, prefix="/api")
    return app
