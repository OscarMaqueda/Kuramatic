"""Photo processing: verify, rotate as shot, strip metadata (GPS!), store as WebP."""
from __future__ import annotations

import io

from PIL import Image, ImageOps, UnidentifiedImageError

from . import storage

Image.MAX_IMAGE_PIXELS = 60_000_000          # refuse decompression bombs
FULL, THUMB = 2048, 640
ALLOWED = {'JPEG', 'PNG', 'WEBP', 'AVIF', 'GIF', 'BMP'}


class PhotoError(ValueError):
    pass


def readable(data: bytes) -> bool:
    """Whether this looks like a photo we accept (only its header is read)."""
    try:
        with Image.open(io.BytesIO(data), formats=list(ALLOWED)) as img:
            return img.format in ALLOWED and img.width > 0 and img.height > 0
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        return False


def save_photo(data: bytes, keep_webp: bool = False) -> tuple[str, int, int]:
    """Store an uploaded image; returns (stored id, width, height). With keep_webp, one that is already
    as we store them (a photo from an export) is kept as it is instead of losing quality again."""
    try:
        # only the decoders of the accepted formats are tried (less code exposed to hostile files)
        img = Image.open(io.BytesIO(data), formats=list(ALLOWED))
        if img.format not in ALLOWED:
            raise PhotoError('unsupported')
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise PhotoError('unreadable') from e
    as_is = keep_webp and img.format == 'WEBP' and max(img.size) <= FULL and not getattr(img, 'is_animated', False) \
        and not {'exif', 'xmp'} & img.info.keys()
    img = ImageOps.exif_transpose(img)        # honour the camera orientation, then forget EXIF
    if img.mode not in ('RGB', 'RGBA'):
        img = img.convert('RGBA' if 'transparency' in img.info or img.mode in ('LA', 'P') else 'RGB')
    stored = storage.new_id()
    full_path, thumb_path = storage.photo_paths(stored)
    full = img.copy()
    full.thumbnail((FULL, FULL), Image.Resampling.LANCZOS)
    if as_is:
        full_path.write_bytes(data)
    else:
        full.save(full_path, 'WEBP', quality=86, method=4)
    thumb = img.copy()
    thumb.thumbnail((THUMB, THUMB), Image.Resampling.LANCZOS)
    thumb.save(thumb_path, 'WEBP', quality=80, method=4)
    return stored, full.width, full.height


def delete_photo(stored: str) -> None:
    storage.safe_unlink(*storage.photo_paths(stored))
