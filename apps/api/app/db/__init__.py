"""
The data layer. Application code gets MongoDB through `Mongo` and the guarded views it hands out;
nothing outside this package imports pymongo (tests/test_architecture.py enforces that).

docs/tenancy.md explains why the views exist and what each one may do.
"""

from .client import Mongo, Tx
from .errors import (
    DbError,
    DuplicateKey,
    MigrationError,
    SchemaViolation,
    TenancyViolation,
    Unavailable,
)
from .migrations import MIGRATIONS
from .scoped import (
    Contains,
    Doc,
    IdentityCollection,
    IdentityDb,
    OrgCollection,
    OrgDb,
    ProjectCollection,
    ProjectDb,
    ScopedCollection,
    WriteResult,
)
from .specs import ID_PATTERN, ID_RE, SPECS, Kind
from .system_access import PURPOSES, Purpose, SystemDb
from .waitlist import Waitlist

__all__ = [
    "ID_PATTERN",
    "ID_RE",
    "MIGRATIONS",
    "PURPOSES",
    "SPECS",
    "Contains",
    "DbError",
    "Doc",
    "DuplicateKey",
    "IdentityCollection",
    "IdentityDb",
    "Kind",
    "MigrationError",
    "Mongo",
    "OrgCollection",
    "OrgDb",
    "ProjectCollection",
    "ProjectDb",
    "Purpose",
    "SchemaViolation",
    "ScopedCollection",
    "SystemDb",
    "TenancyViolation",
    "Tx",
    "Unavailable",
    "Waitlist",
    "WriteResult",
]
