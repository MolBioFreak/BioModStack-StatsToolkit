from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bms_stats_toolkit.routers.assay_analytics import router as assay_router
from bms_stats_toolkit.routers.health import router as health_router


def create_app() -> FastAPI:
    app = FastAPI(
        title="BioModStack Stats Toolkit",
        version="0.1.0",
        description="Optional BioModStack add-on for qPCR, chromatography/HPLC/Empower, DOE, and assay statistics.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(assay_router, prefix="/api/assay-analytics", tags=["assay-analytics"])
    return app


app = create_app()
