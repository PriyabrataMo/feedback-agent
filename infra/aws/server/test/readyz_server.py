"""
A throwaway /readyz for test-deploy.sh: `readyz_server.py MODE PORTFILE`, then it serves on a free port (written to
PORTFILE) until killed. MODE is what the API would answer: ok (200 {"ok": true}), down (503 {"ok": false}),
notok (200 {"ok": false}) or empty (200 {}).
"""

import http.server
import json
import sys

mode, portfile = sys.argv[1], sys.argv[2]
ANSWERS = {
    "ok": (200, {"ok": True}),
    "down": (503, {"ok": False}),
    "notok": (200, {"ok": False}),
    "empty": (200, {}),
}
status, body = ANSWERS[mode]


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
with open(portfile, "w") as f:
    f.write(str(server.server_address[1]))
server.serve_forever()
