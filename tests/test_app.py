import os
import re
import tempfile
import unittest

from app import create_app
from app.security import reset_rate_limits


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        test_pg_url = os.environ.get("TEST_DATABASE_URL", "")
        if test_pg_url:
            import psycopg
            with psycopg.connect(test_pg_url, autocommit=True) as conn:
                conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        self.app = create_app({
            "DATABASE_URL": test_pg_url,
            "DATABASE_PATH": os.path.join(self.tmp.name, "t.db"),
            "UPLOAD_DIR": os.path.join(self.tmp.name, "up"),
            "STORAGE_TYPE": "local",
            "TESTING": True,
            "ADMIN_PASSWORD": "s3cret-pass",
            "ADMIN_PASSWORD_HASH": None,
        })
        # create_app hashes ADMIN_PASSWORD from the merged config
        reset_rate_limits()
        self.c = self.app.test_client()

    def tearDown(self):
        from app.db import close_pg_pool
        close_pg_pool()
        self.tmp.cleanup()

    def token(self, client=None):
        client = client or self.c
        html = client.get("/").get_data(as_text=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    def post_json(self, path, data, token=None, client=None):
        client = client or self.c
        token = token or self.token(client)
        return client.post(path, json=data, headers={"X-CSRF-Token": token})

    def order_payload(self, **kw):
        d = {"name": "Areesha Malik", "phone": "0300-1234567", "email": "", "address": "House 12, Street 4, Gulberg",
             "city": "Lahore", "postal": "54000", "notes": "", "payment": "cod",
             "items": [{"id": 1, "qty": 1}], "promo": ""}
        d.update(kw)
        return d


class PricingTests(Base):
    def test_quote_ignores_client_prices_and_applies_shipping(self):
        r = self.post_json("/api/quote", {"items": [{"id": 1, "qty": 1, "price": 1}], "promo": ""}).get_json()
        self.assertEqual(r["subtotal"], 1450)
        self.assertEqual(r["shipping"], 200)
        self.assertEqual(r["total"], 1650)

    def test_free_shipping_over_threshold_and_promo(self):
        r = self.post_json("/api/quote", {"items": [{"id": 6, "qty": 1}], "promo": "amlaunch20"}).get_json()
        self.assertEqual(r["subtotal"], 3450)
        self.assertEqual(r["discount"], 690)
        self.assertEqual(r["shipping"], 0)
        self.assertEqual(r["total"], 2760)

    def test_free_shipping_uses_post_discount_amount(self):
        # 2 x 1450 = 2900; 20% off = 2320 -> below 2500 so shipping applies
        r = self.post_json("/api/quote", {"items": [{"id": 1, "qty": 2}], "promo": "AMLAUNCH20"}).get_json()
        self.assertEqual((r["discount"], r["shipping"], r["total"]), (580, 200, 2520))

    def test_invalid_inputs_are_ignored(self):
        r = self.post_json("/api/quote", {"items": [{"id": "x", "qty": 1}, {"id": 1, "qty": -5}, {"id": 999, "qty": 1}, "junk"]}).get_json()
        self.assertEqual(r["lines"], [])
        r = self.post_json("/api/quote", {"items": "nope"}).get_json()
        self.assertEqual(r["total"], 0)

    def test_bad_promo_reports_error(self):
        r = self.post_json("/api/quote", {"items": [{"id": 1, "qty": 1}], "promo": "FAKE"}).get_json()
        self.assertIsNone(r["promo"])
        self.assertTrue(r["promo_error"])
        self.assertEqual(r["discount"], 0)

    def test_quantity_capped(self):
        r = self.post_json("/api/quote", {"items": [{"id": 1, "qty": 999}]}).get_json()
        self.assertEqual(r["lines"][0]["qty"], 10)


class OrderTests(Base):
    def test_order_flow_and_stock_decrement(self):
        r = self.post_json("/api/orders", self.order_payload(items=[{"id": 1, "qty": 2}], promo="AMLAUNCH20"))
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        no = r.get_json()["order_no"]
        self.assertRegex(no, r"^AMJ-\d{4}-0001$")
        with self.app.app_context():
            from app.db import get_db
            db = get_db()
            o = db.execute("SELECT * FROM orders WHERE order_no=?", (no,)).fetchone()
            self.assertEqual(o["total"], 2520)
            self.assertEqual(o["phone"], "03001234567")
            self.assertEqual(db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0], 23)
            self.assertEqual(db.execute("SELECT used_count FROM promo_codes WHERE code='AMLAUNCH20'").fetchone()[0], 1)
        # thank-you page only for the session that placed the order
        self.assertEqual(self.c.get(f"/order/{no}/thanks").status_code, 200)
        other = self.app.test_client()
        self.assertEqual(other.get(f"/order/{no}/thanks").status_code, 302)

    def test_order_numbers_increment(self):
        a = self.post_json("/api/orders", self.order_payload()).get_json()["order_no"]
        b = self.post_json("/api/orders", self.order_payload()).get_json()["order_no"]
        self.assertTrue(a.endswith("0001") and b.endswith("0002"))

    def test_validation_errors(self):
        r = self.post_json("/api/orders", self.order_payload(name="A", phone="123", city="Mars", address="x"))
        self.assertEqual(r.status_code, 422)
        f = r.get_json()["fields"]
        for k in ("name", "phone", "city", "address"):
            self.assertIn(k, f)

    def test_empty_cart_rejected(self):
        r = self.post_json("/api/orders", self.order_payload(items=[]))
        self.assertEqual(r.status_code, 409)

    def test_cannot_oversell(self):
        with self.app.app_context():
            from app.db import get_db
            get_db().execute("UPDATE products SET stock=1 WHERE id=1")
        r = self.post_json("/api/orders", self.order_payload(items=[{"id": 1, "qty": 3}]))
        self.assertEqual(r.status_code, 409)
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT stock FROM products WHERE id=1").fetchone()[0], 1)
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_invalid_promo_blocks_order(self):
        r = self.post_json("/api/orders", self.order_payload(promo="NOPE"))
        self.assertEqual(r.status_code, 422)

    def test_tracking_requires_matching_phone(self):
        no = self.post_json("/api/orders", self.order_payload()).get_json()["order_no"]
        tok = self.token()
        bad = self.c.post("/track", data={"order_no": no, "phone": "03111111111", "_csrf": tok})
        self.assertIn("couldn", bad.get_data(as_text=True))
        ok = self.c.post("/track", data={"order_no": no, "phone": "0300 1234567", "_csrf": tok})
        self.assertIn("Order received", ok.get_data(as_text=True))

    def test_xss_in_name_is_escaped(self):
        no = self.post_json("/api/orders", self.order_payload(name="<script>alert(1)</script> Bob")).get_json()["order_no"]
        html = self.c.get(f"/order/{no}/thanks").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)


class SecurityTests(Base):
    def test_csrf_required(self):
        self.token()
        self.assertEqual(self.c.post("/api/quote", json={"items": []}).status_code, 400)
        self.assertEqual(self.c.post("/contact", data={"name": "x"}).status_code, 400)

    def test_headers(self):
        r = self.c.get("/")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")

    def test_no_inline_event_handlers(self):
        for path in ("/", "/shop", "/checkout", "/product/aurelia-orbit-solitaire-ring"):
            html = self.c.get(path).get_data(as_text=True)
            self.assertIsNone(re.search(r"\son(click|error|load|change)=", html), path)

    def test_admin_requires_login(self):
        for p in ("/admin/", "/admin/orders", "/admin/products", "/admin/promos"):
            self.assertEqual(self.c.get(p).status_code, 302)

    def test_production_refuses_weak_config(self):
        os.environ["APP_ENV"] = "production"
        try:
            with self.assertRaises(RuntimeError):
                create_app({"DATABASE_URL": "", "DATABASE_PATH": os.path.join(self.tmp.name, "p.db")})
        finally:
            os.environ["APP_ENV"] = "development"

    def test_rate_limit_orders(self):
        self.app.config["TESTING_NO_RATELIMIT"] = False
        codes = [self.post_json("/api/orders", self.order_payload(items=[])).status_code for _ in range(20)]
        self.assertIn(429, codes)

    def test_honeypot_contact(self):
        tok = self.token()
        self.c.post("/contact", data={"name": "Bot", "message": "spam spam", "email": "a@b.co", "website": "x", "_csrf": tok})
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)


class AdminTests(Base):
    def login(self, client=None):
        client = client or self.c
        tok = self.token(client)
        return client.post("/admin/login", data={"username": "admin", "password": "s3cret-pass", "_csrf": tok})

    def test_login_wrong_password(self):
        tok = self.token()
        r = self.c.post("/admin/login", data={"username": "admin", "password": "bad", "_csrf": tok})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/admin/").status_code, 302)

    def test_login_and_pages(self):
        self.assertEqual(self.login().status_code, 302)
        for p in ("/admin/", "/admin/orders", "/admin/products", "/admin/products/new", "/admin/products/1",
                  "/admin/promos", "/admin/messages", "/admin/reviews"):
            self.assertEqual(self.c.get(p).status_code, 200, p)

    def test_cancel_restocks_and_reopen_deducts(self):
        self.login()
        no = self.post_json("/api/orders", self.order_payload(items=[{"id": 2, "qty": 3}])).get_json()["order_no"]
        with self.app.app_context():
            from app.db import get_db
            oid = get_db().execute("SELECT id FROM orders WHERE order_no=?", (no,)).fetchone()[0]
            stock = lambda: get_db().execute("SELECT stock FROM products WHERE id=2").fetchone()[0]
            self.assertEqual(stock(), 22)
        tok = self.token()
        self.c.post(f"/admin/orders/{oid}", data={"status": "Cancelled", "payment_status": "Unpaid", "_csrf": tok})
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT stock FROM products WHERE id=2").fetchone()[0], 25)
        self.c.post(f"/admin/orders/{oid}", data={"status": "Confirmed", "payment_status": "Unpaid", "_csrf": tok})
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT stock FROM products WHERE id=2").fetchone()[0], 22)

    def test_image_upload_rejects_non_images(self):
        import io
        self.login()
        tok = self.token()
        data = {"name": "Test Ring", "category": "Rings", "price": "999", "stock": "5", "active": "on", "_csrf": tok,
                "image_file": (io.BytesIO(b"<?php echo 1;?>"), "evil.php")}
        r = self.c.post("/admin/products/new", data=data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 422)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        data["image_file"] = (io.BytesIO(png), "ring.png")
        r = self.c.post("/admin/products/new", data=data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        self.assertIn("test-ring", self.c.get("/sitemap.xml").get_data(as_text=True))

    def test_hidden_product_not_sold(self):
        self.login()
        tok = self.token()
        self.c.post("/admin/products/1/toggle", data={"_csrf": tok})
        self.assertEqual(self.c.get("/product/aurelia-orbit-solitaire-ring").status_code, 404)
        r = self.post_json("/api/orders", self.order_payload(items=[{"id": 1, "qty": 1}]), token=tok)
        self.assertEqual(r.status_code, 409)


class ReviewFixTests(Base):
    def login(self):
        tok = self.token()
        self.c.post("/admin/login", data={"username": "admin", "password": "s3cret-pass", "_csrf": tok})

    def add_product(self, name="Delete Me Ring", with_image=True, price="999"):
        import io
        tok = self.token()
        data = {"name": name, "category": "Rings", "price": price, "stock": "4", "active": "on", "_csrf": tok,
                "description": "Test piece", "material": "316L", "collections": ["New Arrivals"]}
        if with_image:
            data["image_file"] = (io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 40), "ring.png")
        return self.c.post("/admin/products/new", data=data, content_type="multipart/form-data")

    def test_owner_can_add_with_image_and_details_then_delete(self):
        self.login()
        r = self.add_product()
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            from app.db import get_db
            row = get_db().execute("SELECT * FROM products WHERE name='Delete Me Ring'").fetchone()
            self.assertTrue(row["image"].startswith("/uploads/"))
            self.assertEqual((row["material"], row["stock"], row["price"]), ("316L", 4, 999))
            pid, img = row["id"], row["image"]
        r_img = self.c.get(img)
        self.assertEqual(r_img.status_code, 200)
        r_img.close()                     # image is served
        self.assertIn("Delete Me Ring", self.c.get("/shop").get_data(as_text=True))
        tok = self.token()
        self.assertEqual(self.c.post(f"/admin/products/{pid}/delete", data={"_csrf": tok}).status_code, 302)
        self.assertNotIn("Delete Me Ring", self.c.get("/shop").get_data(as_text=True))
        self.assertEqual(self.c.get(img).status_code, 404)                     # uploaded file cleaned up
        self.assertEqual(self.c.post(f"/admin/products/{pid}/delete", data={"_csrf": tok}).status_code, 404)

    def test_delete_requires_login_and_csrf(self):
        self.assertEqual(self.c.post("/admin/products/1/delete", data={"_csrf": self.token()}).status_code, 302)
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM products WHERE id=1").fetchone()[0], 1)
        self.login()
        self.assertEqual(self.c.post("/admin/products/1/delete").status_code, 400)   # no CSRF token

    def test_deleting_product_keeps_old_orders_intact(self):
        no = self.post_json("/api/orders", self.order_payload(items=[{"id": 3, "qty": 1}])).get_json()["order_no"]
        self.login()
        self.c.post("/admin/products/3/delete", data={"_csrf": self.token()})
        with self.app.app_context():
            from app.db import get_db
            oid = get_db().execute("SELECT id FROM orders WHERE order_no=?", (no,)).fetchone()[0]
        self.assertEqual(self.c.get(f"/admin/orders/{oid}").status_code, 200)
        tok = self.token()   # cancelling an order whose product no longer exists must not crash
        self.assertEqual(self.c.post(f"/admin/orders/{oid}", data={"status": "Cancelled", "payment_status": "Unpaid", "_csrf": tok}).status_code, 302)

    def test_product_without_image_gets_placeholder_and_page_renders(self):
        self.login()
        self.assertEqual(self.add_product("No Photo Piece", with_image=False).status_code, 302)
        html = self.c.get("/product/no-photo-piece").get_data(as_text=True)
        self.assertIn("placeholder.svg", html)

    def test_price_must_be_positive(self):
        self.login()
        self.assertEqual(self.add_product("Free Ring", price="0").status_code, 422)

    def test_edit_product_updates_details(self):
        self.login()
        tok = self.token()
        r = self.c.post("/admin/products/1", data={"name": "Renamed Ring", "category": "Rings", "price": "1200",
                        "old_price": "1500", "stock": "7", "active": "on", "badge": "Sale", "_csrf": tok,
                        "image_url": "https://example.com/a.jpg"}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            from app.db import get_db
            row = get_db().execute("SELECT * FROM products WHERE id=1").fetchone()
            self.assertEqual((row["name"], row["price"], row["old_price"], row["stock"], row["image"]),
                             ("Renamed Ring", 1200, 1500, 7, "https://example.com/a.jpg"))

    def test_csv_export_and_formula_injection_blocked(self):
        self.post_json("/api/orders", self.order_payload(name="=HYPERLINK(1) Evil"))
        self.login()
        r = self.c.get("/admin/orders.csv")
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        self.assertIn("AMJ-", body)
        self.assertIn("'=HYPERLINK", body)
        self.c.get("/admin/login")
        self.assertEqual(self.app.test_client().get("/admin/orders.csv").status_code, 302)

    def test_backup_download_is_valid_sqlite(self):
        if os.environ.get("TEST_DATABASE_URL"):
            self.skipTest("SQLite backup download only applies in SQLite mode")
        import sqlite3
        self.login()
        r = self.c.post("/admin/backup", data={"_csrf": self.token()})
        self.assertEqual(r.status_code, 200)
        path = os.path.join(self.tmp.name, "dl.db")
        open(path, "wb").write(r.data)
        self.assertEqual(sqlite3.connect(path).execute("SELECT COUNT(*) FROM products").fetchone()[0], 12)

    def test_viewing_contact_and_track_pages_is_never_rate_limited(self):
        self.app.config["TESTING_NO_RATELIMIT"] = False
        codes = {self.c.get(p).status_code for _ in range(30) for p in ("/contact", "/track")}
        self.assertEqual(codes, {200})

    def test_concurrent_orders_cannot_oversell(self):
        import threading
        with self.app.app_context():
            from app.db import get_db
            get_db().execute("UPDATE products SET stock=3 WHERE id=1")
        self.app.config["TESTING_NO_RATELIMIT"] = True
        results = []

        def buy():
            cl = self.app.test_client()
            results.append(self.post_json("/api/orders", self.order_payload(), client=cl, token=self.token(cl)).status_code)
        threads = [threading.Thread(target=buy) for _ in range(12)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sorted(results).count(201), 3, results)
        with self.app.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT stock FROM products WHERE id=1").fetchone()[0], 0)
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM orders").fetchone()[0], 3)


class ProductionAndMigrationTests(Base):
    def login(self):
        tok = self.token()
        self.c.post("/admin/login", data={"username": "admin", "password": "s3cret-pass", "_csrf": tok})

    def test_concurrent_order_numbers_are_unique(self):
        import threading
        self.app.config["TESTING_NO_RATELIMIT"] = True
        order_nos = []
        lock = threading.Lock()

        def buy():
            cl = self.app.test_client()
            res = self.post_json("/api/orders", self.order_payload(), client=cl, token=self.token(cl))
            self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
            with lock:
                order_nos.append(res.get_json()["order_no"])

        threads = [threading.Thread(target=buy) for _ in range(12)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(len(set(order_nos)), 12)
        nums = sorted(int(n.rsplit("-", 1)[1]) for n in order_nos)
        self.assertEqual(nums, list(range(1, 13)))

    def test_promo_max_uses_atomic_under_concurrency(self):
        import threading
        with self.app.app_context():
            from app.db import get_db
            get_db().execute("INSERT INTO promo_codes (code, percent, min_subtotal, max_uses) VALUES ('ONCE2', 10, 0, 2)")
        self.app.config["TESTING_NO_RATELIMIT"] = True
        codes = []
        lock = threading.Lock()

        def buy():
            cl = self.app.test_client()
            res = self.post_json("/api/orders", self.order_payload(promo="ONCE2"), client=cl, token=self.token(cl))
            with lock:
                codes.append(res.status_code)

        threads = [threading.Thread(target=buy) for _ in range(6)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(codes.count(201), 2, codes)

    def test_db_adapter_translation_row_and_rollback(self):
        from app.db import _Row, _translate_sql, get_db
        self.assertEqual(
            _translate_sql("SELECT * FROM products WHERE id = ? AND collections ILIKE '%best%' AND name != '?'"),
            "SELECT * FROM products WHERE id = %s AND collections ILIKE '%%best%%' AND name != '?'",
        )
        row = _Row({"id": 7, "name": "Gold Ring"})
        self.assertEqual(row[0], 7)
        self.assertEqual(row["name"], "Gold Ring")
        self.assertEqual(dict(row), {"id": 7, "name": "Gold Ring"})
        with self.app.app_context():
            db = get_db()
            before = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            with self.assertRaises(RuntimeError):
                with db.transaction():
                    db.execute("INSERT INTO messages (name, email, body) VALUES (?,?,?)", ("Test", "a@b.co", "hello"))
                    raise RuntimeError("boom")
            after = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            self.assertEqual(before, after)

    def test_datetime_handling_in_pkt_promo_and_csv(self):
        from datetime import datetime, timedelta, timezone
        from app.admin import _csv_safe
        from app.pricing import promo_error
        pkt = self.app.jinja_env.filters["pkt"]
        dt_naive = datetime(2026, 6, 1, 12, 0, 0)
        dt_aware = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        dt_pkt = datetime(2026, 6, 1, 17, 0, 0, tzinfo=timezone(timedelta(hours=5)))
        self.assertEqual(pkt(dt_naive), "01 Jun 2026, 05:00 PM")
        self.assertEqual(pkt(dt_aware), "01 Jun 2026, 05:00 PM")
        self.assertEqual(pkt(dt_pkt), "01 Jun 2026, 05:00 PM")
        self.assertEqual(_csv_safe(dt_aware), "2026-06-01 12:00:00")
        past = datetime.now(timezone.utc) - timedelta(days=1)
        future = datetime.now(timezone.utc) + timedelta(days=1)
        self.assertIsNotNone(promo_error({"active": 1, "expires_at": past, "max_uses": None, "used_count": 0, "min_subtotal": 0}, 1000))
        self.assertIsNone(promo_error({"active": 1, "expires_at": future, "max_uses": None, "used_count": 0, "min_subtotal": 0}, 1000))

    def test_admin_product_add_validation_and_clear_image(self):
        import io
        self.login()
        tok = self.token()
        bad = self.c.post("/admin/products/new", data={
            "name": "Bad URL Ring", "category": "Rings", "price": "500", "stock": "5",
            "image_url": "http://insecure.example.com/x.jpg", "_csrf": tok,
        }, content_type="multipart/form-data")
        self.assertEqual(bad.status_code, 422)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        ok = self.c.post("/admin/products/new", data={
            "name": "Clearable Ring", "category": "Rings", "price": "1200", "stock": "5", "active": "on",
            "image_file": (io.BytesIO(png), "ring.png"), "_csrf": tok,
        }, content_type="multipart/form-data")
        self.assertEqual(ok.status_code, 302)
        with self.app.app_context():
            from app.db import get_db
            row = get_db().execute("SELECT id, image FROM products WHERE name='Clearable Ring'").fetchone()
            pid, img = row["id"], row["image"]
        r_img = self.c.get(img)
        self.assertEqual(r_img.status_code, 200)
        r_img.close()
        # Clearing image_url resets to placeholder and deletes old local upload
        clr = self.c.post(f"/admin/products/{pid}", data={
            "name": "Clearable Ring", "category": "Rings", "price": "1200", "stock": "5", "active": "on",
            "image_url": "", "_csrf": self.token(),
        }, content_type="multipart/form-data")
        self.assertEqual(clr.status_code, 302)
        self.assertEqual(self.c.get(img).status_code, 404)

    def test_admin_dashboard_promos_messages_reviews_and_zip_export(self):
        import io
        import zipfile
        tok = self.token()
        self.c.post("/contact", data={"name": "Sara", "email": "sara@example.com", "message": "Price please?", "_csrf": tok})
        self.post_json("/api/orders", self.order_payload())
        self.login()
        tok = self.token()
        self.assertEqual(self.c.post("/admin/promos", data={"action": "add", "code": "EID15", "percent": "15", "min_subtotal": "500", "_csrf": tok}).status_code, 302)
        self.assertEqual(self.c.post("/admin/reviews", data={"action": "add", "name": "Hina", "city": "Lahore", "rating": "5", "body": "Loved it!", "_csrf": tok}).status_code, 302)
        self.assertIn("Hina", self.c.get("/").get_data(as_text=True))
        zres = self.c.get("/admin/export.zip")
        self.assertEqual(zres.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(zres.data)) as zf:
            names = set(zf.namelist())
            self.assertEqual(names, {"products.csv", "orders.csv", "order_items.csv", "order_events.csv", "promo_codes.csv", "messages.csv", "testimonials.csv"})
            self.assertIn("EID15", zf.read("promo_codes.csv").decode("utf-8"))

    def test_admin_mobile_header_and_no_inline_handlers(self):
        self.login()
        for path in ("/admin/", "/admin/orders", "/admin/products", "/admin/products/new", "/admin/promos", "/admin/messages", "/admin/reviews"):
            html = self.c.get(path).get_data(as_text=True)
            self.assertIn('id="admin-nav-btn"', html, path)
            self.assertIn('id="admin-nav"', html, path)
            self.assertIsNone(re.search(r"\son(click|error|load|change)=", html), path)

    def test_shop_search_and_collections(self):
        html = self.c.get("/shop?q=aurelia").get_data(as_text=True)
        self.assertIn("Aurelia Orbit Solitaire Ring", html)
        html_upper = self.c.get("/shop?q=AURELIA").get_data(as_text=True)
        self.assertIn("Aurelia Orbit Solitaire Ring", html_upper)
        col_html = self.c.get("/shop?collection=Best+Sellers").get_data(as_text=True)
        self.assertIn("Aurelia Orbit Solitaire Ring", col_html)

    def test_s3_storage_adapter_mocked(self):
        import io
        import sys
        import types
        from app.storage import S3Storage

        calls = []

        class FakeClient:
            def put_object(self, **kw):
                calls.append(("put", kw))

            def delete_object(self, **kw):
                calls.append(("delete", kw))

            def head_object(self, **kw):
                calls.append(("head", kw))

        fake_boto3 = types.ModuleType("boto3")
        fake_boto3.client = lambda *a, **kw: FakeClient()
        fake_botocore = types.ModuleType("botocore")
        fake_botocore_cfg = types.ModuleType("botocore.config")
        fake_botocore_cfg.Config = lambda **kw: kw
        orig = {k: sys.modules.get(k) for k in ("boto3", "botocore", "botocore.config")}
        sys.modules["boto3"] = fake_boto3
        sys.modules["botocore"] = fake_botocore
        sys.modules["botocore.config"] = fake_botocore_cfg
        try:
            st = S3Storage(
                endpoint_url="https://proj.supabase.co/storage/v1/s3/",
                access_key="ak",
                secret_key="sk",
                bucket="product-images",
                region="ap-south-1",
                public_base_url="https://proj.supabase.co/storage/v1/object/public/product-images/",
            )
            url = st.save(io.BytesIO(b"123"), "abc.png", "image/png")
            self.assertEqual(url, "https://proj.supabase.co/storage/v1/object/public/product-images/abc.png")
            self.assertNotIn("ACL", calls[0][1])
            self.assertTrue(st.exists(url))
            self.assertTrue(st.delete(url))
            self.assertEqual(calls[2][1]["Key"], "abc.png")
        finally:
            for k, v in orig.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_production_s3_config_validation(self):
        orig_env = {k: os.environ.get(k) for k in ("APP_ENV", "SECRET_KEY", "ADMIN_PASSWORD", "STORAGE_TYPE", "S3_ENDPOINT_URL", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_BUCKET")}
        os.environ["APP_ENV"] = "production"
        os.environ["SECRET_KEY"] = "x" * 32
        os.environ["ADMIN_PASSWORD"] = "super-strong-password-123"
        os.environ["STORAGE_TYPE"] = "s3"
        for k in ("S3_ENDPOINT_URL", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_BUCKET"):
            os.environ[k] = ""
        try:
            with self.assertRaises(RuntimeError):
                create_app({"DATABASE_URL": "", "DATABASE_PATH": os.path.join(self.tmp.name, "p.db")})
        finally:
            for k, v in orig_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_vercel_rewrite_middleware_restores_path_and_query(self):
        from werkzeug.test import Client
        from werkzeug.wrappers import Response

        orig_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = ""
        try:
            from api.index import _VercelRewriteMiddleware
        finally:
            if orig_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = orig_db_url

        mw = _VercelRewriteMiddleware(self.app.wsgi_app)
        vc = Client(mw, Response)
        r_home = vc.get("/api/index?__vercel_path=")
        self.assertEqual(r_home.status_code, 200)
        self.assertIn("AM JEWELS", r_home.get_data(as_text=True))

        r_shop = vc.get("/api/index?__vercel_path=shop&category=Rings&q=aurelia")
        self.assertEqual(r_shop.status_code, 200)
        self.assertIn("Aurelia Orbit Solitaire Ring", r_shop.get_data(as_text=True))

        r_css = vc.get("/api/index?__vercel_path=static/css/admin.css&v=3")
        self.assertEqual(r_css.status_code, 200)
        r_css.close()

        r_health = vc.get("/api/index?__vercel_path=healthz")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.get_json(), {"status": "ok"})

    def test_no_exchange_policy_and_deleted_products_stay_deleted(self):
        for path in ("/", "/shop", "/checkout", "/product/aurelia-orbit-solitaire-ring"):
            html = self.c.get(path).get_data(as_text=True).lower()
            self.assertNotIn("7-day", html, path)
            self.assertNotIn("easy exchange", html, path)
            self.assertNotIn("7-day exchange", html, path)
        r_ret = self.c.get("/policy/returns")
        self.assertEqual(r_ret.status_code, 301)
        self.assertTrue(r_ret.location.endswith("/policy/terms"))
        self.assertNotIn("/policy/returns", self.c.get("/sitemap.xml").get_data(as_text=True))
        self.assertIn("do not offer returns or exchanges", self.c.get("/policy/terms").get_data(as_text=True).lower())

        # Deleting all demo products must NOT resurrect them when app restarts
        with self.app.app_context():
            from app.db import get_db
            get_db().execute("DELETE FROM products")
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM products").fetchone()[0], 0)
        restarted = create_app({
            "DATABASE_URL": "",
            "DATABASE_PATH": self.app.config["DATABASE_PATH"],
            "UPLOAD_DIR": self.app.config["UPLOAD_DIR"],
            "STORAGE_TYPE": "local",
            "TESTING": True,
            "ADMIN_PASSWORD": "s3cret-pass",
            "ADMIN_PASSWORD_HASH": None,
        })
        with restarted.app_context():
            from app.db import get_db
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM products").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
