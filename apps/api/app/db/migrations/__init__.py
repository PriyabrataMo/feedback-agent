"""
The ordered list of schema migrations. Add a new `mNNNN_name.py` that exports `MIGRATION` and append
it here; never edit one that has been applied anywhere (the checksum check refuses it).

The list is explicit rather than discovered by scanning the directory so that starting the app does
no filesystem I/O on the event loop and a missing import fails at import time.
"""

from typing import Final

from ..migrate import Migration
from . import (
    m0001_init,
    m0002_integrations,
    m0003_api_tokens,
    m0004_email_jobs,
    m0005_session_started_at,
    m0006_sessions_list,
    m0007_connections,
    m0008_jobs,
    m0009_project_purge,
    m0010_device_codes,
    m0011_triage,
    m0012_session_facets,
    m0013_comments,
    m0014_notifications,
)

MIGRATIONS: Final[tuple[Migration, ...]] = (
    m0001_init.MIGRATION,
    m0002_integrations.MIGRATION,
    m0003_api_tokens.MIGRATION,
    m0004_email_jobs.MIGRATION,
    m0005_session_started_at.MIGRATION,
    m0006_sessions_list.MIGRATION,
    m0007_connections.MIGRATION,
    m0008_jobs.MIGRATION,
    m0009_project_purge.MIGRATION,
    m0010_device_codes.MIGRATION,
    m0011_triage.MIGRATION,
    m0012_session_facets.MIGRATION,
    m0013_comments.MIGRATION,
    m0014_notifications.MIGRATION,
)
