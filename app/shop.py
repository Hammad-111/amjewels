"""Customer-facing pages and JSON API."""
import sqlite3
from datetime import datetime, timedelta, timezone

import psycopg.errors
from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template, request,
                   session, url_for, Response)

PKT = timezone(timedelta(hours=5))

from . import content
from .db import CATEGORIES, COLLECTIONS, get_db
from .notify import notify_owner
from .pricing import product_dict, quote
from .security import check_rate, rate_limit
from .validation import CITIES, PAYMENT_METHODS, clean, normalize_phone, validate_checkout

bp = Blueprint("shop", __name__)

SORTS = {
    "featured": "sort_order ASC, id ASC",
    "price-asc": "price ASC, id ASC",
    "price-desc": "price DESC, id ASC",
    "newest": "id DESC",
}


def _products(where="active = 1", params=(), order="sort_order ASC, id ASC", limit=None):
    sql = f"SELECT * FROM products WHERE {where} ORDER BY {order}"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return [product_dict(r) for r in get_db().execute(sql, params)]


def _fmt(text):
    cfg = current_app.config
    return text.format(
        shipping_fee="Rs. {:,}".format(cfg["SHIPPING_FEE"]),
        free_threshold="Rs. {:,}".format(cfg["FREE_SHIPPING_THRESHOLD"]),
        phone=cfg["PHONE_DISPLAY"], email=cfg["CONTACT_EMAIL"], instagram=cfg["INSTAGRAM_HANDLE"])


# ---------------- Pages ----------------
@bp.route("/")
def home():
    db = get_db()
    is_pg = db.is_postgres
    like_op = "ILIKE" if is_pg else "LIKE"
    featured = _products(f"active = 1 AND collections {like_op} ?", ('%"Best Sellers"%',), limit=8)
    if len(featured) < 4:
        featured = _products(limit=8)
    reviews = db.execute("SELECT * FROM testimonials WHERE active = 1 ORDER BY id DESC LIMIT 6").fetchall()
    cat_info = []
    for c in CATEGORIES:
        r = db.execute("SELECT image, COUNT(*) OVER () AS n FROM products WHERE active = 1 AND category = ? "
                       "ORDER BY sort_order LIMIT 1", (c,)).fetchone()
        if r:
            cat_info.append({"name": c, "image": r["image"], "count": r["n"]})
    faqs = [(q, _fmt(a)) for q, a in content.FAQS[:4]]
    return render_template("home.html", featured=featured, reviews=reviews, cat_info=cat_info, faqs=faqs)


@bp.route("/shop")
def shop():
    cat = request.args.get("category", "")
    col = request.args.get("collection", "")
    sort = request.args.get("sort", "featured")
    q = clean(request.args.get("q", ""), 60)
    db = get_db()
    is_pg = db.is_postgres
    like_op = "ILIKE" if is_pg else "LIKE"
    where, params = ["active = 1"], []
    if cat in CATEGORIES:
        where.append("category = ?"); params.append(cat)
    else:
        cat = ""
    if col in COLLECTIONS:
        where.append(f"collections {like_op} ?"); params.append(f'%"{col}"%')
    else:
        col = ""
    if q:
        where.append(f"(name {like_op} ? OR description {like_op} ?)")
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        params += [like, like]
    products = _products(" AND ".join(where), params, SORTS.get(sort, SORTS["featured"]))
    return render_template("shop.html", products=products, categories=CATEGORIES, collections=COLLECTIONS,
                           cat=cat, col=col, sort=sort if sort in SORTS else "featured", q=q)


@bp.route("/product/<slug>")
def product(slug):
    row = get_db().execute("SELECT * FROM products WHERE slug = ? AND active = 1", (slug,)).fetchone()
    if not row:
        abort(404)
    p = product_dict(row)
    related = _products("active = 1 AND id != ? AND category = ?", (p["id"], p["category"]), limit=4)
    if len(related) < 4:
        extra = _products("active = 1 AND id != ? AND category != ?", (p["id"], p["category"]), limit=4 - len(related))
        related += extra
    return render_template("product.html", p=p, related=related)


@bp.route("/checkout")
def checkout():
    return render_template("checkout.html", cities=CITIES, payments=PAYMENT_METHODS)


@bp.route("/order/<order_no>/thanks")
def thanks(order_no):
    if session.get("last_order") != order_no:
        return redirect(url_for("shop.track"))
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE order_no = ?", (order_no,)).fetchone()
    if not order:
        abort(404)
    items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
    return render_template("thanks.html", order=order, items=items, payments=PAYMENT_METHODS)


@bp.route("/track", methods=["GET", "POST"])
def track():
    if request.method == "POST":
        limited = check_rate("track", 20, 600)
        if limited:
            return limited
    order, items, events, error = None, [], [], None
    form = {"order_no": clean(request.values.get("order_no", ""), 30).upper(),
            "phone": clean(request.values.get("phone", ""), 25)}
    if request.method == "POST":
        phone = normalize_phone(form["phone"])
        db = get_db()
        order = db.execute("SELECT * FROM orders WHERE order_no = ?", (form["order_no"],)).fetchone() if phone else None
        if not order or order["phone"] != phone:
            order = None
            error = "We couldn't find an order with that Order ID and phone number. Please check both and try again."
        else:
            items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
            events = db.execute("SELECT * FROM order_events WHERE order_id = ? ORDER BY id", (order["id"],)).fetchall()
    return render_template("track.html", order=order, items=items, events=events, error=error, form=form)


@bp.route("/about")
def about():
    return render_template("about.html")


@bp.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        limited = check_rate("contact", 6, 3600)
        if limited:
            return limited
    sent, error = False, None
    if request.method == "POST":
        name = clean(request.form.get("name"), 80)
        body = clean(request.form.get("message"), 1500)
        email = clean(request.form.get("email"), 120)
        phone = clean(request.form.get("phone"), 25)
        if request.form.get("website"):  # honeypot field: bots fill it, humans never see it
            return redirect(url_for("shop.contact", sent=1))
        if len(name) < 2 or len(body) < 5 or not (email or phone):
            error = "Please add your name, a message and either an email or phone number."
        else:
            get_db().execute("INSERT INTO messages (name, email, phone, body) VALUES (?,?,?,?)",
                             (name, email, phone, body))
            notify_owner(current_app.config, f"New message from {name}", f"{name}\n{email} {phone}\n\n{body}")
            return redirect(url_for("shop.contact", sent=1))
    return render_template("contact.html", sent=request.args.get("sent") == "1", error=error)


@bp.route("/policy/<key>")
def policy(key):
    if key == "returns":
        return redirect(url_for("shop.policy", key="terms"), code=301)
    pol = content.POLICIES.get(key)
    if key == "faqs":
        return render_template("policy.html", title="Frequently Asked Questions", sections=[],
                               faqs=[(q, _fmt(a)) for q, a in content.FAQS], key=key)
    if not pol:
        abort(404)
    sections = []
    for kind, val in pol["sections"]:
        sections.append((kind, [_fmt(v) for v in val] if kind == "ul" else _fmt(val)))
    return render_template("policy.html", title=pol["title"], sections=sections, faqs=[], key=key)


# ---------------- JSON API ----------------
@bp.route("/api/quote", methods=["POST"])
@rate_limit("quote", 600, 600)
def api_quote():
    data = request.get_json(silent=True) or {}
    return jsonify(quote(get_db(), data.get("items"), data.get("promo"), current_app.config))


@bp.route("/api/products/<int:pid>")
def api_product(pid):
    row = get_db().execute("SELECT * FROM products WHERE id = ? AND active = 1", (pid,)).fetchone()
    if not row:
        return jsonify(error="Not found"), 404
    p = product_dict(row)
    return jsonify({k: p[k] for k in ("id", "slug", "name", "category", "price", "old_price", "badge",
                                      "material", "description", "image", "stock", "discount_pct")})


def _next_order_no(db):
    year = datetime.now(PKT).year
    prefix = f"AMJ-{year}-"
    if db.is_postgres:
        # Transaction-scoped advisory lock prevents duplicate order numbers across concurrent requests
        db.execute("SELECT pg_advisory_xact_lock(1234567890)")
    row = db.execute("SELECT order_no FROM orders WHERE order_no LIKE ? ORDER BY id DESC LIMIT 1", (prefix + "%",)).fetchone()
    n = int(row["order_no"].rsplit("-", 1)[1]) + 1 if row else 1
    return f"{prefix}{n:04d}"


@bp.route("/api/orders", methods=["POST"])
@rate_limit("orders", 15, 3600)
def api_create_order():
    cfg = current_app.config
    data = request.get_json(silent=True) or {}
    customer, errors = validate_checkout(data)
    if errors:
        return jsonify(error="Please fix the highlighted fields.", fields=errors), 422

    db = get_db()
    order_no = None
    q = None
    for attempt in range(2):
        try:
            with db.transaction():
                q = quote(db, data.get("items"), data.get("promo"), cfg)
                if not q["lines"]:
                    return jsonify(error="Your bag is empty or its items are no longer available."), 409
                if q["issues"]:
                    return jsonify(error=q["issues"][0]["message"] + " Please review your bag.", issues=q["issues"]), 409
                if data.get("promo") and q["promo_error"]:
                    return jsonify(error=q["promo_error"], fields={"promo": q["promo_error"]}), 422

                # Lock product rows in deterministic order to prevent deadlocks and overselling
                if db.is_postgres:
                    product_ids = sorted({l["id"] for l in q["lines"]})
                    placeholders = ",".join(["?"] * len(product_ids))
                    db.execute(
                        f"SELECT id, stock FROM products WHERE id IN ({placeholders}) ORDER BY id FOR UPDATE",
                        tuple(product_ids),
                    )

                order_no = _next_order_no(db)
                oid = db.insert(
                    """INSERT INTO orders (order_no, customer_name, phone, email, address, city, postal_code, notes,
                       payment_method, promo_code, subtotal, discount, shipping, total, ip)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (order_no, customer["name"], customer["phone"], customer["email"], customer["address"],
                     customer["city"], customer["postal"], customer["notes"], PAYMENT_METHODS[customer["payment"]],
                     q["promo"], q["subtotal"], q["discount"], q["shipping"], q["total"], request.remote_addr))
                for l in q["lines"]:
                    db.execute("INSERT INTO order_items (order_id, product_id, name, unit_price, qty) VALUES (?,?,?,?,?)",
                               (oid, l["id"], l["name"], l["unit_price"], l["qty"]))
                    moved = db.execute("UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?",
                                       (l["qty"], l["id"], l["qty"])).rowcount
                    if not moved:
                        raise ValueError("stock")
                if q["promo"]:
                    used = db.execute(
                        "UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ? "
                        "AND (max_uses IS NULL OR used_count < max_uses)",
                        (q["promo"],),
                    ).rowcount
                    if not used:
                        raise ValueError("promo")
                db.execute("INSERT INTO order_events (order_id, status, note) VALUES (?,?,?)",
                           (oid, "Pending", "Order received"))
            break
        except (psycopg.errors.UniqueViolation, sqlite3.IntegrityError):
            if attempt == 0:
                continue
            current_app.logger.exception("Order number collision after retry")
            return jsonify(error="Something went wrong on our side. Please try again or WhatsApp us."), 500
        except ValueError as exc:
            if str(exc) == "promo":
                msg = "That promo code has reached its usage limit."
                return jsonify(error=msg, fields={"promo": msg}), 422
            return jsonify(error="Sorry, an item just sold out. Please review your bag."), 409
        except Exception:
            current_app.logger.exception("Order creation failed")
            return jsonify(error="Something went wrong on our side. Please try again or WhatsApp us."), 500

    session["last_order"] = order_no
    current_app.logger.info("order %s total=%s city=%s", order_no, q["total"], customer["city"])
    lines = "\n".join(f"- {l['name']} x{l['qty']} = Rs. {l['line_total']:,}" for l in q["lines"])
    notify_owner(cfg, f"New order {order_no} – Rs. {q['total']:,}",
                 f"{customer['name']} ({customer['phone']}) – {customer['city']}\n{customer['address']}\n"
                 f"Payment: {PAYMENT_METHODS[customer['payment']]}\n\n{lines}\n\nTotal: Rs. {q['total']:,}")
    return jsonify(order_no=order_no, redirect=url_for("shop.thanks", order_no=order_no)), 201


# ---------------- SEO / ops ----------------
@bp.route("/robots.txt")
def robots():
    site = current_app.config["SITE_URL"]
    return Response(f"User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /checkout\nSitemap: {site}/sitemap.xml\n",
                    mimetype="text/plain")


@bp.route("/sitemap.xml")
def sitemap():
    site = current_app.config["SITE_URL"]
    urls = ["/", "/shop", "/about", "/contact", "/track"] + [f"/policy/{k}" for k in ("shipping", "privacy", "terms", "faqs")]
    urls += [f"/product/{r['slug']}" for r in get_db().execute("SELECT slug FROM products WHERE active = 1")]
    body = "".join(f"<url><loc>{site}{u}</loc></url>" for u in urls)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>',
                    mimetype="application/xml")


@bp.route("/healthz")
def healthz():
    get_db().execute("SELECT 1").fetchone()
    return jsonify(status="ok")
