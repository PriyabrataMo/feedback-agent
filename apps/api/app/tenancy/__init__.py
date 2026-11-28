"""
Tenant isolation above the data layer: the scopes that name a tenant, the checks that keep storage
inside one, and the primitives (ids, tokens, passwords, sealed secrets) the control and data planes
build on. docs/tenancy.md is the design; app/db is the layer that enforces it on every query.

This package is the trust boundary. Only code in here may build an OrgScope or a ProjectScope, because
doing so asserts that a credential was verified.
"""

from .errors import (
    Conflict,
    DomainError,
    Forbidden,
    Invalid,
    NotFound,
    RateLimited,
    Unauthenticated,
)
from .scope import OrgScope, ProjectScope, narrow
from .storage import TenantStorage

__all__ = [
    "Conflict",
    "DomainError",
    "Forbidden",
    "Invalid",
    "NotFound",
    "OrgScope",
    "ProjectScope",
    "RateLimited",
    "TenantStorage",
    "Unauthenticated",
    "narrow",
]
