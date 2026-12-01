"""CSRF protection, rate limiting and security headers."""
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import wraps

from flask import abort, current_app, jsonify, request, session


# ---------- CSRF ----------
def csrf_token():
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def verify_csrf():
    sent = request.headers.get("X-CSRF-Token") or request.form.get("_csrf") or ""
    expected = session.get("_csrf", "")
    if not expected or not secrets.compare_digest(sent, expected):
        if request.path.startswith("/api/"):
            resp = jsonify(error="Session expired. Please refresh the page and try again.")
            resp.status_code = 400
            abort(resp)
        abort(400, description="Invalid or missing CSRF token. Refresh the page and try again.")


# ---------- Rate limiting (in-memory, per process) ----------
_lock = threading.Lock()
_hits = defaultdict(deque)


def client_ip():
    return request.remote_addr or "unknown"


def rate_limit(name, limit, per_seconds):
    """Decorator: allow `limit` requests per `per_seconds` for each client IP."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if current_app.config.get("TESTING_NO_RATELIMIT"):
                return fn(*args, **kwargs)
            key = (name, client_ip())
            now = time.monotonic()
            with _lock:
                q = _hits[key]
                while q and now - q[0] > per_seconds:
                    q.popleft()
                if len(q) >= limit:
                    retry = int(per_seconds - (now - q[0])) + 1
                    resp = jsonify(error="Too many requests. Please wait a few minutes and try again.")
                    resp.status_code = 429
                    resp.headers["Retry-After"] = str(retry)
                    return resp
                q.append(now)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def check_rate(name, limit, per_seconds):
    """Imperative variant: returns a 429 response if over the limit, else None. Use for POST-only limits."""
    if current_app.config.get("TESTING_NO_RATELIMIT"):
        return None
    key = (name, client_ip())
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > per_seconds:
            q.popleft()
        if len(q) >= limit:
            resp = jsonify(error="Too many requests. Please wait a few minutes and try again.")
            resp.status_code = 429
            resp.headers["Retry-After"] = str(int(per_seconds - (now - q[0])) + 1)
            return resp
        q.append(now)
    return None


def reset_rate_limits():
    with _lock:
        _hits.clear()


# ---------- Security headers ----------
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data: blob: https:",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
])


def add_security_headers(resp):
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if current_app.config["IS_PRODUCTION"]:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path.startswith(("/admin", "/api")):
        resp.headers["Cache-Control"] = "no-store"
    return resp
