class DbError(Exception):
    """Base class for errors raised by the data layer itself (not by MongoDB)."""


class TenancyViolation(DbError):
    """
    Code tried to read or write outside the scope it was given, or used an operator the data layer
    forbids. This is always a programming error, never a consequence of user input, so it surfaces
    as a 500 and must be investigated; it is never mapped to a 4xx.
    """


class MigrationError(DbError):
    """A migration is malformed, was edited after being applied, or could not be applied."""


class DuplicateKey(DbError):
    """
    A unique index rejected a write. Wraps PyMongo's DuplicateKeyError so nothing outside app/db
    imports pymongo. Carries the index name only: the server's error also echoes the conflicting
    value, which could belong to another tenant, so it is deliberately dropped.
    """

    def __init__(self, collection: str, index: str | None = None):
        super().__init__(f"duplicate key in {collection}" + (f" ({index})" if index else ""))
        self.collection = collection
        self.index = index


class SchemaViolation(DbError):
    """
    MongoDB's $jsonSchema validator rejected a write. Our code built an invalid row, so like
    TenancyViolation this is a bug (500), not something a client can cause. The server's error
    carries the offending document; it is dropped here so row contents never reach logs.
    """

    def __init__(self, collection: str):
        super().__init__(f"document rejected by the {collection} schema validator")
        self.collection = collection


class Unavailable(DbError):
    """MongoDB could not be reached in time (server selection, network, or a failed primary)."""
