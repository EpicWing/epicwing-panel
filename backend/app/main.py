import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import (
    admin,
    agent,
    agent_ws,
    allocations,
    audit,
    auth,
    avatars,
    backups,
    card_backgrounds,
    console_ws,
    deleted_servers,
    eggs,
    health,
    nodes,
    panel,
    server_ddos,
    server_members,
    servers,
    two_factor,
    users,
)
from app.api.admin_database_hosts import router as admin_database_hosts_router
from app.api.admin_mail import router as admin_mail_router
from app.api.admin_notifications import router as admin_notifications_router
from app.api.admin_storage import router as admin_storage_router
from app.api.api_keys import router as api_keys_router
from app.api.bulk_transfer import router as bulk_transfer_router
from app.api.marketplace import router as marketplace_router
from app.api.node_transfer import router as node_transfer_router
from app.api.password_reset import router as password_reset_router
from app.api.schedules import router as schedules_router
from app.api.server_databases import router as server_databases_router
from app.api.ssh_keys import router as ssh_keys_router
from app.api.web import node_router as web_node_router
from app.api.web import router as web_router
from app.config import get_settings
from app.services.agent_errors import AgentFailure, agent_failure_handler
from app.services.scheduler import lifespan

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# A key this short still works, but it protects stored secrets (SMTP password, database
# passwords, TOTP secrets), so it is worth a warning instead of a silent start. Refusing
# to start would strand an existing installation: a new key cannot decrypt the old data.
MIN_ENCRYPTION_KEY_LENGTH = 32


def warn_about_weak_settings(settings) -> None:
    key = settings.epicwing_encryption_key
    if len(key) < MIN_ENCRYPTION_KEY_LENGTH:
        logging.getLogger("epicwing").warning(
            "EPICWING_ENCRYPTION_KEY is only %d characters long and protects the "
            "stored secrets of this panel. Use at least %d characters, for example the "
            'value of `python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"`. '
            "Changing the key makes the existing stored secrets unreadable: enter the SMTP "
            "password, the database passwords and the two-factor secrets again afterwards.",
            len(key),
            MIN_ENCRYPTION_KEY_LENGTH,
        )


def create_app() -> FastAPI:
    settings = get_settings()
    warn_about_weak_settings(settings)

    app = FastAPI(
        title="EpicWing",
        version="0.5.1-beta",
        lifespan=lifespan,
        # API docs are public only in development
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    app.add_exception_handler(AgentFailure, agent_failure_handler)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
        # Reject state-changing requests whose Origin header is not allowed.
        origin = request.headers.get("origin")
        if (
            request.method not in _SAFE_METHODS
            and origin
            and origin not in settings.allowed_origins
        ):
            logging.getLogger("uvicorn.error").warning(
                "Origin %s rejected (allowed: %s). "
                "Set EPICWING_PUBLIC_URL in .env to the address of the panel.",
                origin,
                ", ".join(settings.allowed_origins) or "-",
            )
            return JSONResponse({"detail": "Origin not allowed."}, status_code=403)
        return await call_next(request)

    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(password_reset_router, prefix="/api")
    app.include_router(two_factor.router, prefix="/api")
    app.include_router(users.router, prefix="/api")
    app.include_router(audit.router, prefix="/api")
    app.include_router(audit.server_router, prefix="/api")
    app.include_router(nodes.router, prefix="/api")
    app.include_router(agent.router, prefix="/api")
    app.include_router(agent_ws.router, prefix="/api")
    app.include_router(console_ws.router, prefix="/api")
    app.include_router(eggs.nests_router, prefix="/api")
    app.include_router(eggs.router, prefix="/api")
    app.include_router(allocations.router, prefix="/api")
    app.include_router(servers.router, prefix="/api")
    app.include_router(deleted_servers.router, prefix="/api")
    app.include_router(server_ddos.router, prefix="/api")
    app.include_router(server_members.router, prefix="/api")
    app.include_router(avatars.router, prefix="/api")
    app.include_router(card_backgrounds.router, prefix="/api")
    app.include_router(card_backgrounds.server_router, prefix="/api")
    app.include_router(backups.router, prefix="/api")
    app.include_router(admin.router, prefix="/api")
    app.include_router(admin_mail_router, prefix="/api")
    app.include_router(admin_storage_router, prefix="/api")
    app.include_router(admin_notifications_router, prefix="/api")
    app.include_router(schedules_router, prefix="/api")
    app.include_router(api_keys_router, prefix="/api")
    app.include_router(ssh_keys_router, prefix="/api")
    app.include_router(admin_database_hosts_router, prefix="/api")
    app.include_router(server_databases_router, prefix="/api")
    app.include_router(panel.router, prefix="/api")
    app.include_router(marketplace_router, prefix="/api")
    app.include_router(node_transfer_router, prefix="/api")
    app.include_router(bulk_transfer_router, prefix="/api")
    app.include_router(web_router, prefix="/api")
    app.include_router(web_node_router, prefix="/api")
    return app


app = create_app()
