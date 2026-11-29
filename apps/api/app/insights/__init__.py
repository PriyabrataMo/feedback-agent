"""
What a pile of reports says: the environment each came from and the trends.

`ua` reads a browser's User-Agent once, on the server, so no dashboard has to. `facets` builds the `env` a session
carries from the day it starts and counts its values for the filters. `fingerprint` reduces a finished session to a
signature (its page, the request that failed, the console error). `reads` holds the home page's trends.
"""
