"""Server-side pricing. The browser never decides prices, discounts or shipping."""
import json
from datetime import datetime, timezone

MAX_LINES = 20


def parse_items(raw, max_qty):
    """Validate and merge a client-supplied cart: [{id, qty}] -> {product_id: qty}."""
    merged = {}
    if not isinstance(raw, list) or len(raw) > MAX_LINES:
        return merged
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            pid = int(entry.get("id"))
            qty = int(entry.get("qty"))
        except (TypeError, ValueError):
            continue
        if pid <= 0 or qty <= 0:
            continue
        merged[pid] = min(max_qty, merged.get(pid, 0) + qty)
    return merged


def find_promo(db, code):
    code = (code or "").strip().upper()[:40]
    if not code:
        return None
    return db.execute("SELECT * FROM promo_codes WHERE code = ?", (code,)).fetchone()


def promo_error(promo, subtotal):
    if promo is None:
        return "That promo code is not valid."
    if not promo["active"]:
        return "That promo code is no longer active."
    if promo["expires_at"]:
        try:
            exp = promo["expires_at"]
            if isinstance(exp, str):
                exp = datetime.fromisoformat(exp.replace("Z", "+00:00"))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp < datetime.now(timezone.utc):
                return "That promo code has expired."
        except ValueError:
            pass
    if promo["max_uses"] is not None and promo["used_count"] >= promo["max_uses"]:
        return "That promo code has reached its usage limit."
    if subtotal < promo["min_subtotal"]:
        return "This code needs a minimum order of Rs. {:,}.".format(promo["min_subtotal"])
    return None


def quote(db, raw_items, promo_code, cfg):
    qty_map = parse_items(raw_items, cfg["MAX_QTY_PER_ITEM"])
    lines, issues = [], []
    subtotal = 0
    if qty_map:
        marks = ",".join("?" * len(qty_map))
        rows = {r["id"]: r for r in db.execute(
            f"SELECT * FROM products WHERE id IN ({marks})", list(qty_map))}
        for pid, qty in qty_map.items():
            p = rows.get(pid)
            if p is None or not p["active"]:
                issues.append({"id": pid, "message": "An item in your bag is no longer available and was removed."})
                continue
            if p["stock"] <= 0:
                issues.append({"id": pid, "message": f"{p['name']} is out of stock and was removed."})
                continue
            if qty > p["stock"]:
                issues.append({"id": pid, "message": f"Only {p['stock']} of {p['name']} left; quantity adjusted."})
                qty = p["stock"]
            line_total = p["price"] * qty
            subtotal += line_total
            lines.append({"id": pid, "slug": p["slug"], "name": p["name"], "image": p["image"],
                          "unit_price": p["price"], "qty": qty, "line_total": line_total,
                          "stock": p["stock"]})

    discount, promo_msg, applied = 0, None, None
    if promo_code and promo_code.strip():
        promo = find_promo(db, promo_code)
        promo_msg = promo_error(promo, subtotal) if lines else "Add an item to use a promo code."
        if promo_msg is None:
            applied = promo["code"]
            discount = (subtotal * promo["percent"] + 50) // 100

    after = subtotal - discount
    shipping = 0 if not lines else (0 if after >= cfg["FREE_SHIPPING_THRESHOLD"] else cfg["SHIPPING_FEE"])
    return {
        "lines": lines,
        "count": sum(l["qty"] for l in lines),
        "subtotal": subtotal,
        "discount": discount,
        "shipping": shipping,
        "total": after + shipping,
        "promo": applied,
        "promo_error": promo_msg,
        "issues": issues,
        "free_shipping_threshold": cfg["FREE_SHIPPING_THRESHOLD"],
        "free_shipping_remaining": max(0, cfg["FREE_SHIPPING_THRESHOLD"] - after) if lines else cfg["FREE_SHIPPING_THRESHOLD"],
    }


def product_dict(row):
    d = dict(row)
    d["collections"] = json.loads(d.get("collections") or "[]")
    d["discount_pct"] = (
        round((1 - d["price"] / d["old_price"]) * 100) if d.get("old_price") and d["old_price"] > d["price"] else 0
    )
    return d
