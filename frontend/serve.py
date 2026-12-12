"""
Serve this folder at http://localhost:5173 for development.

Same as `python3 -m http.server`, but tells the browser to check for changed files on every
load, so an edited script is never run from an old cached copy.

    python3 serve.py          # port 5173
    python3 serve.py 5174     # another port
"""

import functools
import http.server
import sys
from pathlib import Path


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5173
    handler = functools.partial(NoCacheHandler, directory=str(Path(__file__).parent))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"Serving the JobConnect frontend at http://localhost:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
