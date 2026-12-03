"""Database adapter supporting SQLite (default) and PostgreSQL with a unified API."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import psycopg
import psycopg.rows
from psycopg_pool import ConnectionPool
from flask import current_app, g

BASE_DIR = Path(__file__).resolve().parent.parent

# SQLite schema (PostgreSQL schema lives in migrations/*.sql)
SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    collections TEXT NOT NULL DEFAULT '[]',
    price INTEGER NOT NULL CHECK (price >= 0),
    old_price INTEGER,
    badge TEXT,
    material TEXT,
    description TEXT,
    image TEXT,
    stock INTEGER NOT NULL DEFAULT 20 CHECK (stock >= 0),
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL UNIQUE,
    customer_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT,
    address TEXT NOT NULL,
    city TEXT NOT NULL,
    postal_code TEXT,
    notes TEXT,
    payment_method TEXT NOT NULL,
    payment_status TEXT NOT NULL DEFAULT 'Unpaid',
    status TEXT NOT NULL DEFAULT 'Pending',
    promo_code TEXT,
    subtotal INTEGER NOT NULL,
    discount INTEGER NOT NULL DEFAULT 0,
    shipping INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL,
    courier TEXT,
    tracking_number TEXT,
    admin_notes TEXT,
    ip TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders(phone);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER,
    name TEXT NOT NULL,
    unit_price INTEGER NOT NULL,
    qty INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS promo_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    percent INTEGER NOT NULL CHECK (percent BETWEEN 1 AND 90),
    min_subtotal INTEGER NOT NULL DEFAULT 0,
    max_uses INTEGER,
    used_count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    body TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS testimonials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    city TEXT,
    body TEXT NOT NULL,
    rating INTEGER NOT NULL DEFAULT 5 CHECK (rating BETWEEN 1 AND 5),
    active INTEGER NOT NULL DEFAULT 1
);
"""

COLLECTIONS = ["New Arrivals", "Best Sellers", "Under Rs. 1,000", "Gift Collection", "Sale Collection"]
CATEGORIES = ["Rings", "Earrings", "Bracelets", "Necklaces", "Gift Sets"]


class _Row(dict):
    """Dict row that also supports integer positional indexing like sqlite3.Row."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _translate_sql(sql: str) -> str:
    """Convert SQLite `?` placeholders to psycopg `%s` outside string literals and escape `%`."""
    out = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif not in_quote and ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _CursorWrapper:
    """Wrap psycopg or sqlite3 cursor with a unified API."""

    def __init__(self, cursor, is_postgres: bool):
        self._cur = cursor
        self._is_pg = is_postgres

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def execute(self, sql: str, params=()):
        if self._is_pg:
            sql = _translate_sql(sql)
        self._cur.execute(sql, params)
        return self

    def executemany(self, sql: str, params_list):
        if self._is_pg:
            sql = _translate_sql(sql)
        self._cur.executemany(sql, params_list)
        return self

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return _Row(row) if self._is_pg else row

    def fetchall(self):
        rows = self._cur.fetchall()
        return [_Row(r) for r in rows] if self._is_pg else rows

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def close(self):
        self._cur.close()


class _ConnectionWrapper:
    """Wrap sqlite3 or psycopg connection with a unified API."""

    def __init__(self, conn, is_postgres: bool):
        self._conn = conn
        self._is_pg = is_postgres

    @property
    def is_postgres(self) -> bool:
        return self._is_pg

    def cursor(self) -> _CursorWrapper:
        return _CursorWrapper(self._conn.cursor(), self._is_pg)

    def execute(self, sql: str, params=()) -> _CursorWrapper:
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, params_list) -> _CursorWrapper:
        return self.cursor().executemany(sql, params_list)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    @contextmanager
    def transaction(self):
        """Explicit write transaction (BEGIN IMMEDIATE on SQLite, BEGIN on Postgres)."""
        self._conn.execute("BEGIN" if self._is_pg else "BEGIN IMMEDIATE")
        try:
            yield self
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def insert(self, sql: str, params=()):
        """Execute INSERT and return the new row ID."""
        if self._is_pg:
            if "RETURNING" not in sql.upper():
                sql = sql.rstrip().rstrip(";") + " RETURNING id"
            cur = self.execute(sql, params)
            row = cur.fetchone()
            return row["id"] if row else None
        cur = self.execute(sql, params)
        return cur._cur.lastrowid


# ──────────────────────────────────────────────────────────────────────
# Connection management
# ──────────────────────────────────────────────────────────────────────
_pg_pool: Optional[ConnectionPool] = None
_pg_pool_dsn: Optional[str] = None
_pg_pool_lock = threading.Lock()


def _is_postgres_config(cfg: dict) -> bool:
    return bool(cfg.get("DATABASE_URL"))


def _is_postgres() -> bool:
    return _is_postgres_config(current_app.config)


def _open_sqlite(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _get_pg_pool(dsn: Optional[str] = None, pool_size: Optional[int] = None) -> ConnectionPool:
    """Get or create the psycopg connection pool for the configured DSN."""
    global _pg_pool, _pg_pool_dsn
    dsn = dsn or current_app.config["DATABASE_URL"]
    pool_size = pool_size or current_app.config.get("DB_POOL_SIZE", 5)
    if _pg_pool is None or _pg_pool_dsn != dsn:
        with _pg_pool_lock:
            if _pg_pool is None or _pg_pool_dsn != dsn:
                if _pg_pool is not None:
                    _pg_pool.close()
                _pg_pool = ConnectionPool(
                    dsn,
                    min_size=1,
                    max_size=max(1, pool_size),
                    kwargs={
                        "row_factory": psycopg.rows.dict_row,
                        "autocommit": True,
                        "prepare_threshold": None,  # safe with Supabase Supavisor transaction pooler
                    },
                )
                _pg_pool_dsn = dsn
    return _pg_pool


def close_pg_pool():
    """Close the global PostgreSQL pool (useful in tests or shutdown)."""
    global _pg_pool, _pg_pool_dsn
    with _pg_pool_lock:
        if _pg_pool is not None:
            _pg_pool.close()
            _pg_pool = None
            _pg_pool_dsn = None


def get_db() -> _ConnectionWrapper:
    """Return a request-scoped database wrapper."""
    if "db" not in g:
        if _is_postgres():
            pool = _get_pg_pool()
            conn = pool.getconn()
            g._pg_conn = conn
            g.db = _ConnectionWrapper(conn, True)
        else:
            conn = _open_sqlite(current_app.config["DATABASE_PATH"])
            g._sqlite_conn = conn
            g.db = _ConnectionWrapper(conn, False)
    return g.db


def close_db(_exc=None):
    """Return or close the request-scoped connection."""
    g.pop("db", None)
    pg_conn = g.pop("_pg_conn", None)
    if pg_conn is not None and _pg_pool is not None:
        _pg_pool.putconn(pg_conn)
    sqlite_conn = g.pop("_sqlite_conn", None)
    if sqlite_conn is not None:
        sqlite_conn.close()


def init_db(app):
    """Apply schema/migrations and seed initial data if empty."""
    if _is_postgres_config(app.config):
        _init_db_postgres(app.config)
    else:
        _init_db_sqlite(app.config)


def _init_db_postgres(cfg: dict):
    pool = _get_pg_pool(cfg["DATABASE_URL"], cfg.get("DB_POOL_SIZE", 5))
    with pool.connection() as raw_conn:
        db = _ConnectionWrapper(raw_conn, True)
        with db.transaction():
            # Prevent race when multiple workers boot at the same time
            db.execute("SELECT pg_advisory_xact_lock(987654321)")
            _run_migrations(db)
            if not db.execute("SELECT 1 FROM schema_migrations WHERE version = 'seed_initial'").fetchone():
                if db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0:
                    _seed(db)
                db.execute("INSERT INTO schema_migrations (version) VALUES ('seed_initial') ON CONFLICT DO NOTHING")


def _init_db_sqlite(cfg: dict):
    conn = _open_sqlite(cfg["DATABASE_PATH"])
    try:
        conn.executescript(SCHEMA_SQLITE)
        db = _ConnectionWrapper(conn, False)
        if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            if db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0:
                _seed(db)
            conn.execute("PRAGMA user_version = 1")
    finally:
        conn.close()


def _run_migrations(db: _ConnectionWrapper):
    """Run pending SQL migrations from <repo>/migrations/ on PostgreSQL."""
    if not db.is_postgres:
        return
    db.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    applied = {r["version"] for r in db.execute("SELECT version FROM schema_migrations").fetchall()}
    migrations_dir = BASE_DIR / "migrations"
    if not migrations_dir.exists():
        return
    for path in sorted(migrations_dir.glob("*.sql")):
        version = path.stem
        if version in applied:
            continue
        sql = path.read_text(encoding="utf-8").strip()
        if sql:
            # Execute raw multi-statement migration script directly (no parameter substitution)
            db._conn.execute(sql)
        db.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))


def _seed(db: _ConnectionWrapper):
    seed_file = Path(__file__).with_name("seed_products.json")
    products = json.loads(seed_file.read_text(encoding="utf-8"))
    for i, p in enumerate(products):
        db.execute(
            """INSERT INTO products (slug, name, category, collections, price, old_price, badge,
               material, description, image, stock, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (slugify(p["name"]), p["name"], p["category"], json.dumps(p["collections"]), p["price"],
             p.get("oldPrice"), p.get("badge"), p.get("material"), p.get("description"), p.get("image"),
             25, i),
        )
    db.execute("INSERT INTO promo_codes (code, percent, min_subtotal) VALUES ('AMLAUNCH20', 20, 0)")
    db.executemany(
        "INSERT INTO testimonials (name, city, body, rating, active) VALUES (?,?,?,5,0)",
        [
            ("Ayesha Tariq", "Lahore", "Sample review (hidden). Replace with a real customer review in Admin > Reviews, then switch it on."),
            ("Zainab Kamran", "Karachi", "Sample review (hidden). Replace with a real customer review in Admin > Reviews, then switch it on."),
            ("Hira Mansoor", "Islamabad", "Sample review (hidden). Replace with a real customer review in Admin > Reviews, then switch it on."),
        ],
    )


def slugify(text: str) -> str:
    import re
    import unicodedata
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"
