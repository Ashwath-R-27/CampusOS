"""Media validation, EXIF/metadata stripping for event posters, and HTTPS URL validation."""

from __future__ import annotations

import io
from urllib.parse import urlparse

from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}

# Guard against decompression bombs
Image.MAX_IMAGE_PIXELS = 25_000_000
MAX_DIMENSION = 4096


class MediaValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def validate_https_registration_url(raw_url: str | None) -> str | None:
    """Validates an optional event registration URL — strictly HTTPS only."""
    if raw_url is None:
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    if len(cleaned) > 2048:
        raise MediaValidationError("Registration link is too long (max 2048 characters).")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise MediaValidationError("Registration link contains invalid characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise MediaValidationError("Registration link must use https:// with a valid domain.")
    host = parsed.hostname or ""
    if not host or "." not in host:
        raise MediaValidationError("Registration link must contain a valid domain name.")
    return cleaned


def sanitize_poster_image(
    raw_bytes: bytes,
    max_bytes: int = 5 * 1024 * 1024,
) -> tuple[bytes, str, str]:
    """
    Validates that raw_bytes is a genuine JPG, PNG, or WebP image within max_bytes,
    applies EXIF orientation, and re-encodes into a fresh image with ALL metadata
    (EXIF, GPS, XMP, IPTC, ICC, PNG text chunks) stripped.
    Returns (sanitized_bytes, content_type, file_extension).
    """
    if not raw_bytes:
        raise MediaValidationError("Uploaded poster file is empty.")
    if len(raw_bytes) > max_bytes:
        mb = round(max_bytes / (1024 * 1024), 1)
        raise MediaValidationError(
            f"Poster exceeds the {mb} MB file size limit.",
            status_code=413,
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise MediaValidationError(
                    "Poster must be a valid JPG, PNG, or WebP image."
                )
            probe.verify()
    except MediaValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise MediaValidationError("Poster file is not a valid JPG, PNG, or WebP image.") from exc

    content_type, ext = ALLOWED_FORMATS[fmt]

    try:
        with Image.open(io.BytesIO(raw_bytes)) as src:
            oriented = ImageOps.exif_transpose(src)
            if oriented.width > MAX_DIMENSION or oriented.height > MAX_DIMENSION:
                oriented.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)

            if fmt == "JPEG":
                if oriented.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", oriented.size, (255, 255, 255))
                    rgba = oriented.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    clean_img = bg
                else:
                    clean_img = oriented.convert("RGB")
            else:
                if oriented.mode in ("RGBA", "LA") or (
                    oriented.mode == "P" and "transparency" in oriented.info
                ):
                    clean_img = oriented.convert("RGBA")
                else:
                    clean_img = oriented.convert("RGB")

            # Rebuild pure pixel buffer so no EXIF, XMP, IPTC, ICC, or text chunks survive
            stripped = Image.frombytes(clean_img.mode, clean_img.size, clean_img.tobytes())

            out = io.BytesIO()
            if fmt == "JPEG":
                stripped.save(out, format="JPEG", quality=88, optimize=True)
            elif fmt == "PNG":
                stripped.save(out, format="PNG", optimize=True)
            else:
                stripped.save(out, format="WEBP", quality=88, method=4)
            return out.getvalue(), content_type, ext
    except MediaValidationError:
        raise
    except Exception as exc:
        raise MediaValidationError("Failed to process poster image.") from exc
