"""AM Jewels storefront – application factory."""
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash

from . import admin, db, security, shop
from .config import load_config

PKT = timezone(timedelta(hours=5))


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.update(load_config(overrides))

    logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if app.config["TRUST_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=app.config["TRUST_PROXY"], x_proto=1, x_host=1)

    pw_hash = app.config["ADMIN_PASSWORD_HASH"] or generate_password_hash(app.config["ADMIN_PASSWORD"])
    app.config["_ADMIN_HASH"] = pw_hash
    app.config["ADMIN_PASSWORD"] = None  # don't keep plaintext around

    Path(app.config["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)
    db.init_db(app)
    app.teardown_appcontext(db.close_db)

    app.register_blueprint(shop.bp)
    app.register_blueprint(admin.bp)

    # ---- CSRF for every state-changing request ----
    @app.before_request
    def _csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            security.verify_csrf()

    app.after_request(security.add_security_headers)

    @app.after_request
    def _cache(resp):
        if request.endpoint == "static" or request.path.startswith("/uploads/"):
            resp.headers["Cache-Control"] = "public, max-age=604800"
        return resp

    @app.route("/uploads/<path:name>")
    def uploads(name):
        return send_from_directory(app.config["UPLOAD_DIR"], name)

    # ---- template helpers ----
    @app.template_filter("money")
    def money(v):
        return "Rs. {:,}".format(int(v or 0))

    @app.template_filter("pkt")
    def pkt(v, fmt="%d %b %Y, %I:%M %p"):
        try:
            if isinstance(v, datetime):
                dt = (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).astimezone(PKT)
            else:
                dt = datetime.strptime(v, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(PKT)
            return dt.strftime(fmt)
        except (TypeError, ValueError):
            return v or ""

    from markupsafe import Markup, escape

    def icon(name, cls=""):
        return Markup(f'<svg class="ic {escape(cls)}" aria-hidden="true"><use href="#i-{escape(name)}"/></svg>')

    app.jinja_env.globals["icon"] = icon

    @app.context_processor
    def _ctx():
        c = app.config
        return {
            "csrf_token": security.csrf_token,
            "cfg": c,
            "wa_link": "https://wa.me/" + c["WHATSAPP_NUMBER"],
            "year": datetime.now(PKT).year,
        }

    # ---- errors ----
    def _error(code, title, message):
        if request.path.startswith("/api/"):
            return jsonify(error=message), code
        return render_template("error.html", code=code, title=title, message=message), code

    app.register_error_handler(400, lambda e: _error(400, "Request problem", getattr(e, "description", "Bad request.")))
    app.register_error_handler(404, lambda e: _error(404, "Page not found", "We couldn't find the page you were looking for."))
    app.register_error_handler(413, lambda e: _error(413, "File too large", "That file is too large (max 6 MB)."))
    app.register_error_handler(429, lambda e: _error(429, "Slow down", "Too many requests. Please wait a moment."))
    app.register_error_handler(500, lambda e: _error(500, "Something went wrong", "An unexpected error occurred. Please try again shortly."))
    return app
