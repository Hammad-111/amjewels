"""Owner admin panel: orders, products, promo codes, messages, reviews."""
import csv
import io
import json
import os
import secrets
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from functools import wraps

from flask import (Blueprint, Response, abort, after_this_request, current_app, flash, redirect,
                   render_template, request, send_file, session, url_for)
from werkzeug.security import check_password_hash

from .db import CATEGORIES, COLLECTIONS, get_db, slugify
from .security import client_ip
from .storage import save_product_image, remove_product_image
from .validation import ORDER_STATUSES, PAYMENT_STATUSES, clean

bp = Blueprint("admin", __name__, url_prefix="/admin")

_failures_lock = threading.Lock()
_failures = {}  # ip -> (count, first_ts) simple lockout


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("admin.login", next=request.path))
        return fn(*a, **kw)
    return wrapper


def _check_credentials(user, pw):
    cfg = current_app.config
    ok_user = secrets.compare_digest(user.encode(), cfg["ADMIN_USERNAME"].encode())
    ok_pw = check_password_hash(cfg["_ADMIN_HASH"], pw)
    return ok_user and ok_pw


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip, now = client_ip(), time.time()
        with _failures_lock:
            if len(_failures) > 500:
                expired = [k for k, (_, ts) in _failures.items() if now - ts > 900]
                for k in expired:
                    _failures.pop(k, None)
            count, first = _failures.get(ip, (0, now))
            if now - first > 900:
                count, first = 0, now
            if count >= 8:
                flash("Too many failed attempts. Try again in 15 minutes.", "error")
                return render_template("admin/login.html"), 429
        if _check_credentials(request.form.get("username", ""), request.form.get("password", "")):
            with _failures_lock:
                _failures.pop(ip, None)
            session.clear()
            session["admin"] = True
            session.permanent = True
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/admin") else url_for("admin.dashboard"))
        with _failures_lock:
            count, first = _failures.get(ip, (0, now))
            if now - first > 900:
                count, first = 0, now
            _failures[ip] = (count + 1, first)
        current_app.logger.warning("failed admin login from %s", ip)
        flash("Incorrect username or password.", "error")
    return render_template("admin/login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


@bp.route("/")
@login_required
def dashboard():
    db = get_db()
    is_pg = db.is_postgres
    one = lambda sql, p=(): db.execute(sql, p).fetchone()[0]
    if is_pg:
        today_sql = "SELECT COUNT(*) FROM orders WHERE (created_at AT TIME ZONE 'Asia/Karachi')::date = (now() AT TIME ZONE 'Asia/Karachi')::date"
        month_sql = ("SELECT COALESCE(SUM(total),0) FROM orders WHERE status NOT IN ('Cancelled','Returned') "
                     "AND date_trunc('month', created_at AT TIME ZONE 'Asia/Karachi') = date_trunc('month', now() AT TIME ZONE 'Asia/Karachi')")
    else:
        today_sql = "SELECT COUNT(*) FROM orders WHERE date(created_at, '+5 hours') = date('now', '+5 hours')"
        month_sql = ("SELECT COALESCE(SUM(total),0) FROM orders WHERE status NOT IN ('Cancelled','Returned') "
                     "AND strftime('%Y-%m', created_at, '+5 hours') = strftime('%Y-%m', 'now', '+5 hours')")
    stats = {
        "pending": one("SELECT COUNT(*) FROM orders WHERE status = 'Pending'"),
        "today": one(today_sql),
        "revenue_month": one(month_sql),
        "unread": one("SELECT COUNT(*) FROM messages WHERE is_read = 0"),
    }
    recent = db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 8").fetchall()
    low = db.execute("SELECT * FROM products WHERE stock <= 5 AND active = 1 ORDER BY stock").fetchall()
    return render_template("admin/dashboard.html", stats=stats, recent=recent, low=low, is_postgres=is_pg)


# ---------------- Orders ----------------
@bp.route("/orders")
@login_required
def orders():
    db = get_db()
    like_op = "ILIKE" if db.is_postgres else "LIKE"
    status = request.args.get("status", "")
    q = clean(request.args.get("q", ""), 40)
    where, params = [], []
    if status in ORDER_STATUSES:
        where.append("status = ?"); params.append(status)
    if q:
        where.append(f"(order_no {like_op} ? OR customer_name {like_op} ? OR phone {like_op} ?)")
        params += [f"%{q}%"] * 3
    sql = "SELECT * FROM orders" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT 300"
    rows = db.execute(sql, params).fetchall()
    return render_template("admin/orders.html", orders=rows, status=status, q=q, statuses=ORDER_STATUSES)


@bp.route("/orders/<int:oid>", methods=["GET", "POST"])
@login_required
def order_detail(oid):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    if not order:
        abort(404)
    if request.method == "POST":
        new_status = request.form.get("status", order["status"])
        pay_status = request.form.get("payment_status", order["payment_status"])
        if new_status not in ORDER_STATUSES or pay_status not in PAYMENT_STATUSES:
            abort(400)
        courier = clean(request.form.get("courier"), 40)
        tracking = clean(request.form.get("tracking_number"), 60)
        admin_notes = clean(request.form.get("admin_notes"), 600)
        note = clean(request.form.get("event_note"), 200)
        gone = ("Cancelled", "Returned")
        with db.transaction():
            items = db.execute("SELECT product_id, qty FROM order_items WHERE order_id = ?", (oid,)).fetchall()
            if order["status"] not in gone and new_status in gone:
                for it in items:
                    if it["product_id"]:
                        db.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (it["qty"], it["product_id"]))
            elif order["status"] in gone and new_status not in gone:
                for it in items:
                    if it["product_id"]:
                        if db.is_postgres:
                            db.execute("UPDATE products SET stock = GREATEST(0, stock - ?) WHERE id = ?", (it["qty"], it["product_id"]))
                        else:
                            db.execute("UPDATE products SET stock = MAX(0, stock - ?) WHERE id = ?", (it["qty"], it["product_id"]))
            updated_at_sql = "now()" if db.is_postgres else "datetime('now')"
            db.execute(f"""UPDATE orders SET status=?, payment_status=?, courier=?, tracking_number=?, admin_notes=?,
                          updated_at={updated_at_sql} WHERE id=?""",
                       (new_status, pay_status, courier, tracking, admin_notes, oid))
            if new_status != order["status"] or note:
                default = {"Confirmed": "Order confirmed", "Dispatched": "Parcel handed to courier",
                           "Delivered": "Delivered", "Cancelled": "Order cancelled", "Returned": "Parcel returned"}
                db.execute("INSERT INTO order_events (order_id, status, note) VALUES (?,?,?)",
                           (oid, new_status, note or default.get(new_status, new_status)))
        flash("Order updated.", "ok")
        return redirect(url_for("admin.order_detail", oid=oid))
    items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (oid,)).fetchall()
    events = db.execute("SELECT * FROM order_events WHERE order_id = ? ORDER BY id DESC", (oid,)).fetchall()
    wa_phone = "92" + order["phone"][1:]
    return render_template("admin/order.html", o=order, items=items, events=events, wa_phone=wa_phone,
                           statuses=ORDER_STATUSES, pay_statuses=PAYMENT_STATUSES)


@bp.route("/orders/<int:oid>/slip")
@login_required
def order_slip(oid):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    if not order:
        abort(404)
    items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (oid,)).fetchall()
    return render_template("admin/slip.html", o=order, items=items)


def _csv_safe(v):
    if isinstance(v, datetime):
        v = (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v   # block spreadsheet formula injection


@bp.route("/orders.csv")
@login_required
def orders_csv():
    db = get_db()
    if db.is_postgres:
        sql = """SELECT o.*, (SELECT string_agg(name || ' x' || qty, '; ') FROM order_items i
                               WHERE i.order_id = o.id) AS items FROM orders o ORDER BY o.id DESC"""
    else:
        sql = """SELECT o.*, (SELECT group_concat(name || ' x' || qty, '; ') FROM order_items i
                               WHERE i.order_id = o.id) AS items FROM orders o ORDER BY o.id DESC"""
    rows = db.execute(sql).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Order", "Date (UTC)", "Name", "Phone", "Email", "Address", "City", "Items", "Subtotal", "Discount",
                "Shipping", "Total", "Payment", "Payment status", "Status", "Courier", "Tracking"])
    for r in rows:
        w.writerow([_csv_safe(x) for x in (r["order_no"], r["created_at"], r["customer_name"], r["phone"], r["email"],
                    r["address"], r["city"], r["items"], r["subtotal"], r["discount"], r["shipping"], r["total"],
                    r["payment_method"], r["payment_status"], r["status"], r["courier"], r["tracking_number"])])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=amjewels-orders.csv"})


@bp.route("/export.zip")
@login_required
def export_zip():
    """Export all tables as CSV files inside a ZIP archive (works on both SQLite and PostgreSQL)."""
    db = get_db()
    tables = ("products", "orders", "order_items", "order_events", "promo_codes", "messages", "testimonials")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        for table in tables:
            rows = db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            if rows:
                cols = list(dict(rows[0]).keys())
                w.writerow(cols)
                for r in rows:
                    d = dict(r)
                    w.writerow([_csv_safe(d[c]) for c in cols])
            zf.writestr(f"{table}.csv", "\ufeff" + buf.getvalue())
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Response(zbuf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f"attachment; filename=amjewels-export-{stamp}.zip"})


@bp.route("/backup", methods=["POST"])
@login_required
def backup():
    db = get_db()
    if db.is_postgres:
        flash("Backups are handled by your database provider (enable daily backups).", "ok")
        return redirect(url_for("admin.dashboard"))

    import sqlite3
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    src, dest = sqlite3.connect(current_app.config["DATABASE_PATH"]), sqlite3.connect(path)
    try:
        src.backup(dest)          # consistent snapshot even while orders are coming in
    finally:
        dest.close()
        src.close()

    @after_this_request
    def _cleanup(resp):
        try:
            os.remove(path)
        except OSError:
            pass
        return resp
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return send_file(path, as_attachment=True, download_name=f"amjewels-backup-{stamp}.db")


# ---------------- Products ----------------
PLACEHOLDER = "/static/img/placeholder.svg"


def _int_or_none(v):
    if v is None:
        return None
    try:
        v = str(v).strip()
        return int(v) if v != "" else None
    except ValueError:
        return None


@bp.route("/products")
@login_required
def products():
    rows = get_db().execute("SELECT * FROM products ORDER BY sort_order, id").fetchall()
    return render_template("admin/products.html", products=rows)


@bp.route("/products/new", methods=["GET", "POST"])
@bp.route("/products/<int:pid>", methods=["GET", "POST"])
@login_required
def product_form(pid=None):
    db = get_db()
    row = db.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone() if pid else None
    if pid and not row:
        abort(404)
    if request.method == "POST":
        f = request.form
        name = clean(f.get("name"), 120)
        price, old_price, stock = _int_or_none(f.get("price")), _int_or_none(f.get("old_price")), _int_or_none(f.get("stock"))
        category = f.get("category", "")
        cols = [c for c in f.getlist("collections") if c in COLLECTIONS]
        errs = []
        if len(name) < 3:
            errs.append("Name is required (at least 3 characters).")
        if price is None or price < 1:
            errs.append("Enter a valid price (at least Rs. 1).")
        if old_price is not None and price is not None and old_price <= price:
            old_price = None
        if stock is None or stock < 0:
            errs.append("Enter a valid stock quantity.")
        if category not in CATEGORIES:
            errs.append("Choose a category.")
        image = row["image"] if row else ""
        try:
            uploaded = save_product_image(request.files.get("image_file"))
            if uploaded:
                image = uploaded
            elif "image_url" in f:
                raw_url = clean(f.get("image_url"), 500)
                if raw_url == "":
                    image = PLACEHOLDER
                elif raw_url.startswith(("https://", "/uploads/", "/static/")):
                    image = raw_url
                else:
                    errs.append("Image URL must start with https:// or /uploads/.")
        except ValueError as e:
            errs.append(str(e))
        if not image:
            image = PLACEHOLDER
        if errs:
            for e in errs:
                flash(e, "error")
            return render_template("admin/product_form.html", p=f, pid=pid, categories=CATEGORIES,
                                   collections=COLLECTIONS, selected=cols, image=image), 422
        data = (name, category, json.dumps(cols), price, old_price, clean(f.get("badge"), 30) or None,
                clean(f.get("material"), 160), clean(f.get("description"), 800), image, stock,
                1 if f.get("active") else 0)
        if pid:
            db.execute("""UPDATE products SET name=?, category=?, collections=?, price=?, old_price=?, badge=?,
                          material=?, description=?, image=?, stock=?, active=? WHERE id=?""", data + (pid,))
            if row["image"] != image:
                remove_product_image(row["image"], db)
        else:
            slug, n = slugify(name), 1
            while db.execute("SELECT 1 FROM products WHERE slug = ?", (slug,)).fetchone():
                n += 1
                slug = f"{slugify(name)}-{n}"
            mx_row = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM products").fetchone()
            mx = mx_row["next_order"]
            db.execute("""INSERT INTO products (name, category, collections, price, old_price, badge, material,
                          description, image, stock, active, slug, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       data + (slug, mx))
        flash("Product saved.", "ok")
        return redirect(url_for("admin.products"))
    p = dict(row) if row else {"active": 1, "stock": 20, "category": "Rings"}
    selected = json.loads(p.get("collections") or "[]") if row else []
    return render_template("admin/product_form.html", p=p, pid=pid, categories=CATEGORIES,
                           collections=COLLECTIONS, selected=selected, image=p.get("image", ""))


@bp.route("/products/<int:pid>/delete", methods=["POST"])
@login_required
def product_delete(pid):
    db = get_db()
    row = db.execute("SELECT name, image FROM products WHERE id = ?", (pid,)).fetchone()
    if not row:
        abort(404)
    db.execute("DELETE FROM products WHERE id = ?", (pid,))   # past orders keep their own name/price snapshot
    remove_product_image(row["image"], db)
    flash(f"Deleted “{row['name']}”. Past orders are not affected.", "ok")
    return redirect(url_for("admin.products"))


@bp.route("/products/<int:pid>/stock", methods=["POST"])
@login_required
def product_stock(pid):
    stock = _int_or_none(request.form.get("stock"))
    if stock is None or stock < 0:
        abort(400)
    get_db().execute("UPDATE products SET stock = ? WHERE id = ?", (stock, pid))
    flash("Stock updated.", "ok")
    return redirect(url_for("admin.products"))


@bp.route("/products/<int:pid>/toggle", methods=["POST"])
@login_required
def product_toggle(pid):
    get_db().execute("UPDATE products SET active = 1 - active WHERE id = ?", (pid,))
    return redirect(url_for("admin.products"))


# ---------------- Promo codes ----------------
@bp.route("/promos", methods=["GET", "POST"])
@login_required
def promos():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "toggle":
            db.execute("UPDATE promo_codes SET active = 1 - active WHERE id = ?", (_int_or_none(request.form.get("id")),))
        elif action == "add":
            code = clean(request.form.get("code"), 30).upper().replace(" ", "")
            pct = _int_or_none(request.form.get("percent"))
            minimum = _int_or_none(request.form.get("min_subtotal")) or 0
            max_uses = _int_or_none(request.form.get("max_uses"))
            if not code or pct is None or not 1 <= pct <= 90:
                flash("Enter a code and a discount between 1 and 90%.", "error")
            elif db.execute("SELECT 1 FROM promo_codes WHERE code = ?", (code,)).fetchone():
                flash("That code already exists.", "error")
            else:
                db.execute("INSERT INTO promo_codes (code, percent, min_subtotal, max_uses) VALUES (?,?,?,?)",
                           (code, pct, minimum, max_uses))
                flash("Promo code added.", "ok")
        return redirect(url_for("admin.promos"))
    return render_template("admin/promos.html", promos=db.execute("SELECT * FROM promo_codes ORDER BY id DESC").fetchall())


# ---------------- Messages ----------------
@bp.route("/messages", methods=["GET", "POST"])
@login_required
def messages():
    db = get_db()
    if request.method == "POST":
        mid = _int_or_none(request.form.get("id"))
        if request.form.get("action") == "delete":
            db.execute("DELETE FROM messages WHERE id = ?", (mid,))
        else:
            db.execute("UPDATE messages SET is_read = 1 - is_read WHERE id = ?", (mid,))
        return redirect(url_for("admin.messages"))
    return render_template("admin/messages.html", messages=db.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 200").fetchall())


# ---------------- Reviews ----------------
@bp.route("/reviews", methods=["GET", "POST"])
@login_required
def reviews():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        rid = _int_or_none(request.form.get("id"))
        if action == "toggle":
            db.execute("UPDATE testimonials SET active = 1 - active WHERE id = ?", (rid,))
        elif action == "delete":
            db.execute("DELETE FROM testimonials WHERE id = ?", (rid,))
        elif action == "add":
            name, body = clean(request.form.get("name"), 60), clean(request.form.get("body"), 400)
            if name and body:
                db.execute("INSERT INTO testimonials (name, city, body, rating, active) VALUES (?,?,?,?,1)",
                           (name, clean(request.form.get("city"), 40), body,
                            min(5, max(1, _int_or_none(request.form.get("rating")) or 5))))
                flash("Review added.", "ok")
        return redirect(url_for("admin.reviews"))
    return render_template("admin/reviews.html", reviews=db.execute("SELECT * FROM testimonials ORDER BY id DESC").fetchall())
