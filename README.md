# AM Jewels – Online Store (Flask + SQLite/PostgreSQL)

Storefront with a 3D WebGL hero ring, cart, checkout (COD / Easypaisa / bank), order tracking,
and an owner admin panel at `/admin`.

## Run locally

    pip install -r requirements.txt
    python -m flask --app wsgi run        # http://127.0.0.1:5000
    # admin: /admin  (user: admin, password: admin12345 – development only)
    python -m unittest tests.test_app     # 36 tests

## Database: SQLite (default) or PostgreSQL

By default the app uses a local SQLite database (`data/amjewels.db`). This works perfectly for
small shops on hosts with a persistent disk (Render Disk, Railway Volume, Fly.io Volume, VPS).

**Switch to PostgreSQL** when:
- Your host has **no persistent disk** (ephemeral filesystem)
- You want **managed backups / high availability**
- You plan to run **multiple workers/processes** (SQLite + gunicorn workers = corruption risk)

To use PostgreSQL, set `DATABASE_URL` in your environment:

    DATABASE_URL=postgresql://user:pass@host:5432/dbname?sslmode=require

The app will automatically:
- Apply `migrations/*.sql` on startup (and seed demo items only if `products` is empty)
- Use connection pooling (configurable via `DB_POOL_SIZE`, compatible with Supabase Supavisor poolers)
- Use transaction-scoped advisory locks (`pg_advisory_xact_lock`) for order number uniqueness
- Use `SELECT ... FOR UPDATE` for stock concurrency control

### Rollback plan

Keep your local/disk `data/amjewels.db` untouched during migration. If anything goes wrong in production: unset `DATABASE_URL`, redeploy, and the shop falls back to SQLite (export any intermediate Postgres orders via Admin → Orders → Export CSV or Dashboard → Export CSV ZIP).

### Migrating from SQLite to PostgreSQL

If you have an existing SQLite shop and want to move to PostgreSQL:

    python scripts/migrate_sqlite_to_postgres.py data/amjewels.db "postgresql://user:pass@host:5432/dbname"

This copies all tables (preserving IDs), converts timestamps, resets sequences, and verifies row counts.
Re-running refuses unless you pass `--force`.

## Product Image Storage: Local (default) or S3-compatible

By default product images are stored on the local filesystem (`UPLOAD_DIR`). On hosts with an
ephemeral filesystem they disappear on every deploy.

**Switch to S3-compatible storage** (Supabase Storage, Cloudflare R2, AWS S3) by setting:

    STORAGE_TYPE=s3
    S3_ENDPOINT_URL=https://<project-ref>.supabase.co/storage/v1/s3
    S3_ACCESS_KEY=...
    S3_SECRET_KEY=...
    S3_BUCKET=product-images
    S3_REGION=ap-south-1
    S3_PUBLIC_URL=https://<project-ref>.supabase.co/storage/v1/object/public/product-images

Leave `S3_ACL` empty for Supabase Storage / Cloudflare R2 public buckets. The same validation applies (JPG/PNG/WEBP, 6 MB limit, magic-byte check, random filename).

## Go live (pick one)

All options need: `SECRET_KEY`, `ADMIN_PASSWORD`, `SITE_URL`, and either:
- A **persistent disk** mounted at `/data` (for SQLite + local images), OR
- `DATABASE_URL` (for PostgreSQL) + `STORAGE_TYPE=s3` (for cloud images)

The app refuses to start in production with a missing/weak secret or default admin password.

* **Render / Railway / Fly.io (Docker):** deploy this folder, add a persistent volume at `/data` (if using SQLite), set env vars.
* **VPS (Ubuntu):** `docker build -t amjewels . && docker run -d -p 8000:8000 -v amj:/data --env-file .env amjewels`,
  then put Nginx/Caddy in front for HTTPS and point your domain to it.
* Free hosts with no persistent disk will lose orders on restart unless you use PostgreSQL + S3 storage.

## Daily use (owner)

Admin → **Products**: add a product (photo upload + price, old price, stock, material, description, collections),
edit anything, switch **Live/Hidden**, or **Delete** it for good (past orders keep their own copy of the details).
Admin → Orders: confirm, add courier + tracking number, mark Paid, print packing slip, WhatsApp the customer.
Cancelling an order restocks items. Products: edit prices, stock, upload photos. Promos and reviews are editable too.
**Backup:** Dashboard → *Download backup* (weekly, SQLite only), and copy `/data/uploads` (product photos, local only).
Orders → *Export CSV* for accounting.
On PostgreSQL: backups are handled by your provider (enable daily backups in dashboard).

## Before launch checklist

1. Upload real product photos in Admin → Products (current ones are Unsplash placeholders).
2. Add genuine customer reviews (sample ones are hidden) in Admin → Reviews.
3. Set `BANK_DETAILS`, check Easypaisa title, and test one real COD order end to end.
4. Review wording in `app/content.py` (policies, FAQs) to match your actual terms.

## Local note

`APP_ENV=production` sets secure cookies, which only work over HTTPS. Locally just run in the default development mode.

## Known limits

SQLite handles a small shop comfortably (hundreds of orders/day). One gunicorn worker is intentional.
Rate limiting is in-memory. No online card payments or automatic WhatsApp sending are built in.
On PostgreSQL with multiple workers, rate limiting requires Redis (not yet implemented).

## Environment variables

See `.env.example` for all configurable options:

- **Required for production:** `SECRET_KEY`, `ADMIN_PASSWORD`, `SITE_URL`
- **Database:** `DATABASE_URL` (PostgreSQL), `DATABASE_PATH`, `DB_POOL_SIZE`
- **Storage:** `STORAGE_TYPE` (local/s3), `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`, `S3_REGION`, `S3_PUBLIC_URL`
- **Business:** `SHIPPING_FEE`, `FREE_SHIPPING_THRESHOLD`, `WHATSAPP_NUMBER`, `EASYPAISA_NUMBER`, `EASYPAISA_TITLE`, `BANK_DETAILS`
- **Email (optional):** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `NOTIFY_EMAIL`