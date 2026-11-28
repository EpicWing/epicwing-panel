import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import UserAvatar
from app.security.sessions import CurrentAuth
from app.services import images

router = APIRouter(prefix="/avatars", tags=["avatars"])
DbSession = Annotated[Session, Depends(get_db)]

MAX_BYTES = 1024 * 1024


@router.put("/me", status_code=status.HTTP_204_NO_CONTENT)
async def upload_avatar(request: Request, auth: CurrentAuth, db: DbSession) -> Response:
    # The avatar is stored as sent (small, shown tiny). It is served with nosniff and a
    # strict CSP, so a crafted file cannot do anything in the browser.
    data = await images.read_limited(request, MAX_BYTES, "The image must not exceed 1 MB.")
    content_type = images.require_image(data)
    digest = hashlib.sha256(data).hexdigest()
    row = db.get(UserAvatar, auth.user.id)
    if row is None:
        db.add(
            UserAvatar(user_id=auth.user.id, content_type=content_type, data=data, sha256=digest)
        )
    else:
        row.content_type = content_type
        row.data = data
        row.sha256 = digest
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_avatar(auth: CurrentAuth, db: DbSession) -> Response:
    row = db.get(UserAvatar, auth.user.id)
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{user_id}")
def get_avatar(user_id: uuid.UUID, request: Request, auth: CurrentAuth, db: DbSession) -> Response:
    row = db.get(UserAvatar, user_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No avatar.")
    etag = f'"{row.sha256}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "private, no-cache",
        **images.SAFE_IMAGE_HEADERS,
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=row.data, media_type=row.content_type, headers=headers)
