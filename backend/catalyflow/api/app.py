from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from catalyflow import __version__
from catalyflow.api import flows, kb, runs, system
from catalyflow.api.flows import IssuesError, issues_response


def create_app() -> FastAPI:
    app = FastAPI(title="CatalyFlow", version=__version__)
    app.include_router(system.router, prefix="/api")
    app.include_router(flows.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(kb.router, prefix="/api")

    @app.exception_handler(IssuesError)
    async def handle_issues(_: Request, exc: IssuesError) -> JSONResponse:
        return issues_response(exc.issues)

    return app
