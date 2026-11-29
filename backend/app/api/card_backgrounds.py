"""Card backgrounds: the bundled motifs and the own image of a server."""

import asyncio
import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ServerCardImage
from app.security.server_access import ServerAccess, ServerPermission, server_access
from app.security.sessions import CurrentAuth
from app.services import audit, card_backgrounds, images

router = APIRouter(prefix="/card-backgrounds", tags=["card-backgrounds"])
server_router = APIRouter(prefix="/servers", tags=["servers"])
DbSession = Annotated[Session, Depends(get_db)]
CardView = Annotated[ServerAccess, Depends(server_access(ServerPermission.VIEW))]
CardManage = Annotated[ServerAccess, Depends(server_access(ServerPermission.SETTINGS_UPDATE))]

# The URLs carry a content hash (?v=...), so the browser may keep the file for a year
# and never needs to ask again. A new image means a new URL.
IMMUTABLE = "private, max-age=31536000, immutable"


class PresetOut(BaseModel):
    key: str
    label: str
    url: str
    is_default: bool


@router.get("")
def list_presets(_auth: CurrentAuth) -> list[PresetOut]:
    reg = card_backgrounds.registry()
    return [
        PresetOut(
            key=p.key,
            label=p.label,
            url=card_backgrounds.preset_url(p.key),
            is_default=p.key == reg.default,
        )
        for p in reg.presets.values()
    ]


@router.get("/{key}")
def get_preset(key: str, _auth: CurrentAuth) -> FileResponse:
    preset = card_backgrounds.registry().presets.get(key)
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown card background.")
    return FileResponse(
        preset.path,
        media_type=preset.media_type,
        headers={"Cache-Control": IMMUTABLE, **images.SAFE_IMAGE_HEADERS},
    )


@server_router.get("/{server_id}/card-background")
def get_server_image(request: Request, auth: CardView, db: DbSession) -> Response:
    row = db.get(ServerCardImage, auth.server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No own card background.")
    etag = f'"{row.sha256}"'
    headers = {"ETag": etag, "Cache-Control": IMMUTABLE, **images.SAFE_IMAGE_HEADERS}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=row.data, media_type=row.content_type, headers=headers)


@server_router.put("/{server_id}/card-background", status_code=status.HTTP_204_NO_CONTENT)
async def upload_server_image(request: Request, auth: CardManage, db: DbSession) -> Response:
    data = await images.read_limited(
        request, card_backgrounds.MAX_UPLOAD_BYTES, "The image must not exceed 8 MB."
    )
    images.require_image(data)
    try:
        # Decoding and encoding take a moment for large photos, so not on the event loop.
        optimized = await asyncio.to_thread(
            images.fit_webp, data, card_backgrounds.WIDTH, card_backgrounds.HEIGHT
        )
    except images.ImageError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Image processing is not available on this panel."
        ) from None
    digest = hashlib.sha256(optimized).hexdigest()
    server = auth.server
    row = db.get(ServerCardImage, server.id)
    if row is None:
        db.add(
            ServerCardImage(
                server_id=server.id, content_type="image/webp", data=optimized, sha256=digest
            )
        )
    else:
        row.content_type = "image/webp"
        row.data = optimized
        row.sha256 = digest
    server.card_background_image = digest
    server.card_background_mode = "upload"
    db.commit()
    audit.record(
        db,
        "server.update",
        actor_id=auth.user.id,
        target_type="server",
        target_id=str(server.id),
        ip=audit.client_ip(request),
        details={"name": server.name, "fields": ["card_background_image"]},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@server_router.delete("/{server_id}/card-background", status_code=status.HTTP_204_NO_CONTENT)
def delete_server_image(request: Request, auth: CardManage, db: DbSession) -> Response:
    server = auth.server
    row = db.get(ServerCardImage, server.id)
    if row is not None:
        db.delete(row)
    server.card_background_image = None
    if server.card_background_mode == "upload":
        server.card_background_mode = "auto"
    db.commit()
    audit.record(
        db,
        "server.update",
        actor_id=auth.user.id,
        target_type="server",
        target_id=str(server.id),
        ip=audit.client_ip(request),
        details={"name": server.name, "fields": ["card_background_image"]},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
