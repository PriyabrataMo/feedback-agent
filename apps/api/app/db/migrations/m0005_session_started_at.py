"""
0005: an index on `sessions.started_at` alone. The platform's daily session ceiling counts the sessions every
tenant started in the last day (the `session_budget` purpose), and the per-project indexes all begin with a
tenant id. Without it the count is still right, only a scan.
"""

from ..ddl import CreateIndex
from ..migrate import Migration

STEPS = (CreateIndex("sessions", "started_at", (("started_at", -1),)),)

MIGRATION = Migration("0005", "session_started_at", STEPS)
