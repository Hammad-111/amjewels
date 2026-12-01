#!/usr/bin/env python3
"""
SQLite to PostgreSQL migration script for AM Jewels.

Usage:
    python scripts/migrate_sqlite_to_postgres.py <sqlite_path> <database_url> [--dry-run] [--force]

Example:
    python scripts/migrate_sqlite_to_postgres.py data/amjewels.db postgresql://user:pass@host:5432/dbname

This script:
1. Copies tables in FK order: products, promo_codes, testimonials, messages, orders, order_items, order_events
2. Converts timestamp strings to timestamptz (SQLite values are UTC)
3. Resets identity sequences with setval(pg_get_serial_sequence(...), max(id))
4. Verifies row counts per table and prints a summary
5. Is safe to re-run (refuses to run on a non-empty target unless --force)
"""
import argparse
import re
import sys
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT_DIR = Path(__file__).resolve().parent.parent


TABLES_IN_ORDER = [
    "products",
    "promo_codes",
    "testimonials",
    "messages",
    "orders",
    "order_items",
    "order_events",
]

# Columns that are timestamps in SQLite (TEXT) but timestamptz in PostgreSQL
TIMESTAMP_COLS = {
    "products": ["created_at"],
    "orders": ["created_at", "updated_at"],
    "order_events": ["created_at"],
    "promo_codes": ["expires_at"],
    "messages": ["created_at"],
}


def parse_args():
    p = argparse.ArgumentParser(description="Migrate AM Jewels SQLite database to PostgreSQL")
    p.add_argument("sqlite_path", help="Path to SQLite database file")
    p.add_argument("database_url", help="PostgreSQL connection URL")
    p.add_argument("--dry-run", action="store_true", help="Do not write to PostgreSQL, just show what would be done")
    p.add_argument("--force", action="store_true", help="Allow migration even if target tables are not empty")
    return p.parse_args()


def connect_sqlite(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def connect_pg(url):
    return psycopg.connect(url, row_factory=dict_row)


def get_sqlite_counts(sqlite_conn):
    counts = {}
    for table in TABLES_IN_ORDER:
        cur = sqlite_conn.execute(f"SELECT COUNT(*) FROM {table}")
        counts[table] = cur.fetchone()[0]
    return counts


def get_pg_counts(pg_conn):
    counts = {}
    for table in TABLES_IN_ORDER:
        cur = pg_conn.execute(f"SELECT COUNT(*) FROM {table}")
        counts[table] = cur.fetchone()["count"]
    return counts


def check_target_empty(pg_conn):
    counts = get_pg_counts(pg_conn)
    return all(c == 0 for c in counts.values())


def migrate_table(sqlite_conn, pg_conn, table, dry_run=False):
    print(f"  Migrating {table}...", end=" ", flush=True)
    
    # Get column names from SQLite
    cols = [c[1] for c in sqlite_conn.execute(f"PRAGMA table_info({table})").fetchall()]
    col_list = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    
    # Fetch all rows from SQLite
    rows = sqlite_conn.execute(f"SELECT * FROM {table}").fetchall()
    
    if not rows:
        print("0 rows (empty)")
        return 0
    
    # Convert rows for PostgreSQL
    pg_rows = []
    ts_cols = TIMESTAMP_COLS.get(table, [])
    for row in rows:
        row_dict = dict(row)
        for col in ts_cols:
            val = row_dict.get(col)
            if val:
                # SQLite stores UTC timestamps as TEXT, convert to datetime
                if isinstance(val, str):
                    try:
                        # Parse and make timezone-aware UTC
                        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        row_dict[col] = dt
                    except ValueError:
                        # If parsing fails, leave as-is (will be handled by PostgreSQL)
                        pass
        pg_rows.append(tuple(row_dict[c] for c in cols))
    
    if not dry_run:
        # Insert into PostgreSQL
        with pg_conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})",
                pg_rows
            )
        pg_conn.commit()
    
    print(f"{len(pg_rows)} rows")
    return len(pg_rows)


def ensure_schema(pg_conn, dry_run=False):
    migrations_dir = ROOT_DIR / "migrations"
    if not migrations_dir.exists() or dry_run:
        return
    with pg_conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        applied = {r["version"] for r in cur.execute("SELECT version FROM schema_migrations").fetchall()}
        for path in sorted(migrations_dir.glob("*.sql")):
            version = path.stem
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8").strip()
            if sql:
                pg_conn.execute(sql)
            cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
    pg_conn.commit()


def reset_sequences(pg_conn, dry_run=False):
    print("  Resetting identity sequences...", end=" ", flush=True)
    if not dry_run:
        with pg_conn.cursor() as cur:
            for table in TABLES_IN_ORDER:
                cur.execute(
                    f"SELECT setval(pg_get_serial_sequence(%s, 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {table}",
                    (table,),
                )
            pg_conn.commit()
        print("done")
    else:
        print("(skipped in dry-run)")


def main():
    args = parse_args()

    sqlite_path = Path(args.sqlite_path)
    if not sqlite_path.exists():
        print(f"Error: SQLite file not found: {sqlite_path}", file=sys.stderr)
        sys.exit(1)

    safe_url = re.sub(r"://([^:]+):([^@]+)@", r"://\1:***@", args.database_url)
    print(f"SQLite source: {sqlite_path}")
    print(f"PostgreSQL target: {safe_url}")
    print(f"Dry run: {args.dry_run}")
    print()

    sqlite_conn = connect_sqlite(sqlite_path)
    pg_conn = connect_pg(args.database_url)

    try:
        ensure_schema(pg_conn, args.dry_run)
        # Check target (skip if tables don't exist yet during dry-run)
        try:
            empty = check_target_empty(pg_conn)
        except psycopg.errors.UndefinedTable:
            pg_conn.rollback()
            empty = True

        if not args.force and not empty:
            print("Error: Target PostgreSQL database is not empty. Use --force to override.", file=sys.stderr)
            sys.exit(1)

        if not args.force:
            print("Target database is empty. Proceeding...")
        
        # Get source counts
        print("Source row counts:")
        src_counts = get_sqlite_counts(sqlite_conn)
        for table, count in src_counts.items():
            print(f"  {table}: {count}")
        print()
        
        # Migrate tables
        print("Migrating tables:")
        total_rows = 0
        for table in TABLES_IN_ORDER:
            total_rows += migrate_table(sqlite_conn, pg_conn, table, args.dry_run)
        
        # Reset sequences
        if not args.dry_run:
            reset_sequences(pg_conn)
        
        # Verify
        if args.dry_run:
            print()
            print(f"Dry run complete: {total_rows} rows would be migrated (no changes written).")
            return

        print()
        print("Verification:")
        tgt_counts = get_pg_counts(pg_conn)
        all_ok = True
        for table in TABLES_IN_ORDER:
            src = src_counts.get(table, 0)
            tgt = tgt_counts.get(table, 0)
            status = "OK" if src == tgt else "MISMATCH"
            if src != tgt:
                all_ok = False
            print(f"  {table}: source={src}, target={tgt} [{status}]")
        
        print()
        print(f"Total rows migrated: {total_rows}")
        if all_ok:
            print("SUCCESS: All row counts match!")
        else:
            print("WARNING: Some row counts do not match!")
            sys.exit(1)
            
    finally:
        sqlite_conn.close()
        pg_conn.close()


if __name__ == "__main__":
    main()