"""
What a pile of reports says: the environment each one came from, and which reports are the same problem.

`ua` reads a browser's User-Agent once, on the server, so no dashboard has to. `facets` builds the `env` a session
carries from the day it starts (browser, OS, device, release, environment, host, page, viewport, language) and counts
those values for the filters. `fingerprint` reduces a finished session to a signature (its page, the request that
failed, the console error) and an issue id: reports with the same signature are one issue, so an "issue" is a view
over sessions, not a collection of its own. `issues` and `stats` are the reads over them (docs/insights.md).
"""
