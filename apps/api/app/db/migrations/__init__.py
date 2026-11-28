"""
The ordered list of schema migrations. Add a new `mNNNN_name.py` that exports `MIGRATION` and append
it here; never edit one that has been applied anywhere (the checksum check refuses it).

The list is explicit rather than discovered by scanning the directory so that starting the app does
no filesystem I/O on the event loop and a missing import fails at import time.
"""

from typing import Final

from ..migrate import Migration
from . import m0001_init, m0002_google_identity

MIGRATIONS: Final[tuple[Migration, ...]] = (
    m0001_init.MIGRATION,
    m0002_google_identity.MIGRATION,
)
