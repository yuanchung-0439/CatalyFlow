import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from catalyflow import __version__
from catalyflow.api import (
    approvals,
    audit,
    dashboard,
    flows,
    hooks,
    kb,
    notifications,
    runs,
    schedules,
    system,
    templates,
    tests,
)
from catalyflow.api.flows import IssuesError, issues_response
from catalyflow.templates import import_templates

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        await import_templates()
    except Exception:
        logger.exception("無法匯入內建範本，主控台仍可使用，稍後重新啟動會再試一次")
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="CatalyFlow", version=__version__, lifespan=lifespan)
    app.include_router(system.router, prefix="/api")
    app.include_router(flows.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(kb.router, prefix="/api")
    app.include_router(templates.router, prefix="/api")
    app.include_router(audit.router, prefix="/api")
    app.include_router(approvals.router, prefix="/api")
    app.include_router(tests.router, prefix="/api")
    app.include_router(hooks.router, prefix="/api")
    app.include_router(dashboard.router, prefix="/api")
    app.include_router(schedules.router, prefix="/api")
    app.include_router(notifications.router, prefix="/api")

    @app.exception_handler(IssuesError)
    async def handle_issues(_: Request, exc: IssuesError) -> JSONResponse:
        return issues_response(exc.issues)

    return app
