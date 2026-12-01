"""Input validation helpers for customer-facing forms."""
import re

CITIES = ["Lahore", "Karachi", "Islamabad", "Rawalpindi", "Faisalabad", "Multan", "Peshawar",
          "Sialkot", "Gujranwala", "Quetta", "Bahawalpur", "Other City"]
PAYMENT_METHODS = {
    "cod": "Cash on Delivery (COD)",
    "easypaisa": "Easypaisa",
    "bank": "Bank Transfer",
}
ORDER_STATUSES = ["Pending", "Confirmed", "Dispatched", "Delivered", "Cancelled", "Returned"]
PAYMENT_STATUSES = ["Unpaid", "Paid", "Refunded"]

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


def clean(value, max_len):
    if not isinstance(value, str):
        return ""
    return _CTRL.sub("", value).strip()[:max_len]


def normalize_phone(raw):
    """Return a Pakistani mobile number as 03XXXXXXXXX, or None if invalid."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0092"):
        digits = digits[4:]
    elif digits.startswith("92"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = digits[1:]
    if re.fullmatch(r"3\d{9}", digits):
        return "0" + digits
    return None


def validate_checkout(data):
    errors = {}
    out = {
        "name": clean(data.get("name"), 80),
        "phone": normalize_phone(clean(data.get("phone"), 25)),
        "email": clean(data.get("email"), 120).lower(),
        "address": clean(data.get("address"), 250),
        "city": clean(data.get("city"), 40),
        "postal": clean(data.get("postal"), 10),
        "notes": clean(data.get("notes"), 400),
        "payment": clean(data.get("payment"), 20),
    }
    if len(out["name"]) < 3:
        errors["name"] = "Please enter your full name."
    if not out["phone"]:
        errors["phone"] = "Enter a valid mobile number, e.g. 03XX-XXXXXXX."
    if out["email"] and not _EMAIL.match(out["email"]):
        errors["email"] = "That email address does not look right."
    if len(out["address"]) < 10:
        errors["address"] = "Please enter your complete delivery address."
    if out["city"] not in CITIES:
        errors["city"] = "Please choose your city."
    if out["postal"] and not re.fullmatch(r"\d{4,6}", out["postal"]):
        errors["postal"] = "Postal code should be 4-6 digits."
    if out["payment"] not in PAYMENT_METHODS:
        errors["payment"] = "Please choose a payment method."
    return out, errors
