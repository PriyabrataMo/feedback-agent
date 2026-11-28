"""
Which recordings the platform accepts, and the one content type it signs for each.

The SDK reports what the browser's recorder produced ("video/webm;codecs=vp8,opus"). The server never
signs that string. The extension it maps to picks the object key (`TenantStorage.media_key`), and the
server signs the bare type for that extension, so a pilot's page can only ever make us sign one of two
fixed values. The SDK must then PUT with exactly the type the server returns: object storage includes
a signed content type in the signature, and an upload that says anything else is refused.
"""

from typing import Final

MEDIA_TYPES: Final = {"webm": "video/webm", "mp4": "video/mp4"}
_EXTENSION_OF: Final = {content_type: ext for ext, content_type in MEDIA_TYPES.items()}
_MAX_LENGTH: Final = 200


def media_extension(content_type: object) -> str | None:
    """
    The extension ("webm" or "mp4") for the type a recorder reported, or None if it is not one we accept.
    The type matches case-insensitively; parameters after the `;` (codecs) are read as present and
    otherwise ignored. Anything that is not short printable ASCII is refused outright.
    """
    if (
        not isinstance(content_type, str)
        or len(content_type) > _MAX_LENGTH
        or not content_type.isascii()
        or not content_type.isprintable()
    ):
        return None
    return _EXTENSION_OF.get(content_type.partition(";")[0].strip(" \t").lower())
