"""Configuration, read from environment variables (or a local .env file)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv():
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def load_config(overrides=None):
    _load_dotenv()
    env = os.environ.get("APP_ENV", "development").lower()
    production = env == "production"

    secret = os.environ.get("SECRET_KEY")
    admin_password = os.environ.get("ADMIN_PASSWORD")
    admin_hash = os.environ.get("ADMIN_PASSWORD_HASH")

    if production:
        missing = []
        if not secret or len(secret) < 32:
            missing.append("SECRET_KEY (32+ random characters)")
        if not (admin_password or admin_hash):
            missing.append("ADMIN_PASSWORD or ADMIN_PASSWORD_HASH")
        if admin_password in ("admin12345", "change-me", "password"):
            missing.append("a non-default ADMIN_PASSWORD")
        if os.environ.get("STORAGE_TYPE", "local").lower() == "s3":
            for var in ("S3_ENDPOINT_URL", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_BUCKET"):
                if not os.environ.get(var):
                    missing.append(var)
        if missing:
            raise RuntimeError("Production start refused. Set: " + "; ".join(missing))
    else:
        secret = secret or "dev-only-secret-key-do-not-use-in-production"
        if not (admin_password or admin_hash):
            admin_password = "admin12345"  # development only

    on_vercel = bool(os.environ.get("VERCEL"))
    default_data_dir = Path("/tmp") if on_vercel else (BASE_DIR / "data")

    cfg = {
        "ENV": env,
        "IS_PRODUCTION": production,
        "SECRET_KEY": secret,
        "DATABASE_URL": os.environ.get("DATABASE_URL", ""),
        "DATABASE_PATH": os.environ.get("DATABASE_PATH", str(default_data_dir / "amjewels.db")),
        "UPLOAD_DIR": os.environ.get("UPLOAD_DIR", str(default_data_dir / "uploads")),
        "DB_POOL_SIZE": _int("DB_POOL_SIZE", 2 if on_vercel else 5),
        "MAX_CONTENT_LENGTH": 6 * 1024 * 1024,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": production,
        "PERMANENT_SESSION_LIFETIME": 60 * 60 * 8,
        "TRUST_PROXY": _int("TRUST_PROXY", 1 if production else 0),
        # Admin
        "ADMIN_USERNAME": os.environ.get("ADMIN_USERNAME", "admin"),
        "ADMIN_PASSWORD": admin_password,
        "ADMIN_PASSWORD_HASH": admin_hash,
        # Business settings
        "SITE_URL": os.environ.get("SITE_URL", "https://shopamjewels.com").rstrip("/"),
        "BRAND_NAME": "AM Jewels",
        "CURRENCY": "Rs.",
        "SHIPPING_FEE": _int("SHIPPING_FEE", 200),
        "FREE_SHIPPING_THRESHOLD": _int("FREE_SHIPPING_THRESHOLD", 2500),
        "MAX_QTY_PER_ITEM": _int("MAX_QTY_PER_ITEM", 10),
        "WHATSAPP_NUMBER": os.environ.get("WHATSAPP_NUMBER", "923259843894"),  # intl format, no +
        "PHONE_DISPLAY": os.environ.get("PHONE_DISPLAY", "0325-9843894"),
        "CONTACT_EMAIL": os.environ.get("CONTACT_EMAIL", "areeshamalik1419@gmail.com"),
        "INSTAGRAM_HANDLE": os.environ.get("INSTAGRAM_HANDLE", "_amjewelsofficial"),
        "EASYPAISA_NUMBER": os.environ.get("EASYPAISA_NUMBER", "03259843894"),
        "EASYPAISA_TITLE": os.environ.get("EASYPAISA_TITLE", "AM Jewels / Areesha Malik"),
        "BANK_DETAILS": os.environ.get("BANK_DETAILS", ""),  # e.g. "Meezan Bank | Title | IBAN PK.."
        # Optional email notifications (new order alerts to the owner)
        "SMTP_HOST": os.environ.get("SMTP_HOST", ""),
        "SMTP_PORT": _int("SMTP_PORT", 587),
        "SMTP_USER": os.environ.get("SMTP_USER", ""),
        "SMTP_PASSWORD": os.environ.get("SMTP_PASSWORD", ""),
        "NOTIFY_EMAIL": os.environ.get("NOTIFY_EMAIL", os.environ.get("CONTACT_EMAIL", "")),
        # Storage (local or S3-compatible: Cloudflare R2, Supabase, AWS)
        "STORAGE_TYPE": os.environ.get("STORAGE_TYPE", "local"),
        "S3_ENDPOINT_URL": os.environ.get("S3_ENDPOINT_URL", ""),
        "S3_ACCESS_KEY": os.environ.get("S3_ACCESS_KEY", ""),
        "S3_SECRET_KEY": os.environ.get("S3_SECRET_KEY", ""),
        "S3_BUCKET": os.environ.get("S3_BUCKET", ""),
        "S3_REGION": os.environ.get("S3_REGION", "auto"),
        "S3_PUBLIC_URL": os.environ.get("S3_PUBLIC_URL", ""),
        "S3_ACL": os.environ.get("S3_ACL", ""),
        "TESTING": False,
    }
    if overrides:
        cfg.update(overrides)
    return cfg
