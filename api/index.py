"""Vercel serverless WSGI entrypoint."""
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import create_app


class _VercelRewriteMiddleware:
    """Restore original PATH_INFO when Vercel rewrites `/(.*)` to `/api/index?__vercel_path=$1`."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        qs = environ.get("QUERY_STRING", "")
        if "__vercel_path=" in qs:
            pairs = parse_qsl(qs, keep_blank_values=True)
            vpath = None
            kept = []
            for k, v in pairs:
                if k == "__vercel_path":
                    vpath = v
                else:
                    kept.append((k, v))
            if vpath is not None:
                environ["PATH_INFO"] = "/" + vpath.lstrip("/")
                environ["QUERY_STRING"] = urlencode(kept)
        return self.wsgi_app(environ, start_response)


app = create_app()
app.wsgi_app = _VercelRewriteMiddleware(app.wsgi_app)
