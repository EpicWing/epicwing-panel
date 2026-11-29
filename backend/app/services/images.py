"""Shared helpers for image uploads (avatars, card backgrounds)."""

import io

from fastapi import HTTPException, Request, status

# Headers for every image the panel serves from user uploads. The browser must never
# guess another type or run anything from the response.
SAFE_IMAGE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


def detect(data: bytes) -> str | None:
    """Detects the image type from the file header. The Content-Type from the client does not count.

    SVG is never allowed, it can carry scripts.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def read_limited(request: Request, max_bytes: int, too_large: str) -> bytes:
    """Reads the raw request body and stops as soon as it gets larger than max_bytes."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    buffer = bytearray()
    async for chunk in request.stream():
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    return bytes(buffer)


def require_image(data: bytes) -> str:
    content_type = detect(data)
    if content_type is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PNG, JPEG and WebP images are allowed."
        )
    return content_type


class ImageError(ValueError):
    """The file has a valid header but cannot be decoded or is too large in pixels."""


# Upper bound for the decoded size. Protects against decompression bombs: a small file
# that unpacks to gigabytes of pixels.
MAX_PIXELS = 40_000_000


def fit_webp(data: bytes, width: int, height: int, quality: int = 80) -> bytes:
    """Scales and crops the image to exactly width x height and encodes it as WebP.

    Re-encoding also drops metadata (EXIF, GPS) and anything hidden in the file.
    """
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover - depends on the installation
        raise RuntimeError("Pillow is not installed.") from exc

    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ImageError("Only PNG, JPEG and WebP images are allowed.")
            if source.width * source.height > MAX_PIXELS:
                raise ImageError("The image has too many pixels.")
            if source.width < 64 or source.height < 32:
                raise ImageError("The image is too small.")
            # Only the first frame of animated images.
            source.seek(0)
            image = ImageOps.exif_transpose(source)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            if image.mode == "RGBA":
                # Cards have a dark background, so transparency is flattened onto it.
                flat = Image.new("RGB", image.size, (14, 14, 18))
                flat.paste(image, mask=image.getchannel("A"))
                image = flat
            fitted = ImageOps.fit(image, (width, height), Image.Resampling.LANCZOS)
    except ImageError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageError("The image could not be read.") from exc
    out = io.BytesIO()
    fitted.save(out, "WEBP", quality=quality, method=5)
    return out.getvalue()
