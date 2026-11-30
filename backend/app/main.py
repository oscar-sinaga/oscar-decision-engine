"""FastAPI application factory for OSCAR Decision Engine."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.shared.config import get_settings
from app.shared.domain.error_handlers import register_error_handlers
from app.shared.logging import configure_logging
from app.shared.logging.decision_metrics import DecisionHttpMetrics
from app.shared.logging.middleware import CorrelationMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)

    app = FastAPI(
        title="OSCAR Decision Engine",
        version="0.1.0",
        description=(
            "Internal credit-risk decision engine: configurable rules and strategies, "
            "immutable decision traces, simulation, manual review, and audit."
        ),
    )
    decision_metrics = DecisionHttpMetrics()
    app.state.decision_http_metrics = decision_metrics
    app.add_middleware(CorrelationMiddleware, decision_metrics=decision_metrics)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Correlation-Id"],
        expose_headers=["X-Request-ID", "X-Correlation-ID"],
    )
    register_error_handlers(app)
    app.include_router(api_router)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    return app


app = create_app()
