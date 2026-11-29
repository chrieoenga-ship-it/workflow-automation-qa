"""Generate the synthetic sample data, the API failure scenarios and the expected outcomes.

    python scripts/generate_data.py

Deterministic (fixed seed). All people are fictional; every email address uses
the reserved example.com / example.org / example.net domains.
"""

from __future__ import annotations

import csv
import json
import random
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SEED = 20261129
FIELDS = ["order_id", "customer_name", "customer_email", "product_sku", "quantity", "unit_price", "currency",
          "order_date", "country"]

FIRST = ["Amara", "Bastien", "Chloe", "Daniel", "Elif", "Farid", "Grace", "Hugo", "Ines", "Jonas", "Kofi", "Lea",
         "Malik", "Nadia", "Oscar", "Priya", "Quentin", "Rosa", "Samir", "Tess", "Uma", "Victor", "Wanjiru", "Yann",
         "Zoe", "Aline", "Brice", "Celine", "Dario", "Esther"]
LAST = ["Abara", "Bernard", "Costa", "Dubois", "Eriksen", "Fontaine", "Garcia", "Haddad", "Ivanova", "Jansen",
        "Kamau", "Laurent", "Moreau", "Novak", "Okafor", "Petit", "Quinn", "Rossi", "Silva", "Traore", "Umar",
        "Vidal", "Wekesa", "Xu", "Yilmaz", "Zimmer"]
DOMAINS = ["example.com", "example.org", "example.net"]
COUNTRIES = ["FR", "FR", "FR", "BE", "DE", "ES", "IT", "NL", "PT", "IE", "GB", "US", "KE"]
CURRENCY_BY_COUNTRY = {"GB": "GBP", "US": "USD", "KE": "USD"}


def load_catalog():
    data = json.loads((ROOT / "config" / "catalog.json").read_text(encoding="utf-8"))
    return data["products"]


def base_orders(rng: random.Random, n: int) -> list[dict]:
    catalog = load_catalog()
    orders = []
    for i in range(1, n + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        product = rng.choice(catalog)
        lo, hi = Decimal(product["price_min"]), Decimal(product["price_max"])
        price = (lo + (hi - lo) * Decimal(rng.random())).quantize(Decimal("0.01"))
        max_qty = 3 if price > 500 else (10 if price > 100 else 25)
        country = rng.choice(COUNTRIES)
        month = rng.randint(1, 11)
        day = rng.randint(1, 20 if month == 11 else 28)
        orders.append({
            "order_id": f"ORD-{i:06d}",
            "customer_name": f"{first} {last}",
            "customer_email": f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@{rng.choice(DOMAINS)}",
            "product_sku": product["sku"],
            "quantity": str(rng.randint(1, max_qty)),
            "unit_price": f"{price:.2f}",
            "currency": CURRENCY_BY_COUNTRY.get(country, "EUR"),
            "order_date": f"2026-{month:02d}-{day:02d}",
            "country": country,
        })
    return orders


def main() -> None:
    rng = random.Random(SEED)
    base = base_orders(rng, 150)
    by_id = {o["order_id"]: o for o in base}
    next_id = iter(range(201, 400))

    def new(**changes) -> dict:
        template = dict(rng.choice(base))
        template.update(order_id=f"ORD-{next(next_id):06d}")
        template.update(changes)
        return template

    # (row dict, expected codes, description). Copies of originals must come after them.
    injected: list[tuple[dict, list[str], str, str | None]] = []
    for src in ["ORD-000007", "ORD-000033", "ORD-000058", "ORD-000101", "ORD-000140"]:
        injected.append((dict(by_id[src]), ["E_DUPLICATE_ORDER_ID"], f"exact copy of {src}", src))
    for src in ["ORD-000015", "ORD-000072", "ORD-000096", "ORD-000123"]:
        injected.append((dict(by_id[src], order_id=f"ORD-{next(next_id):06d}"), ["E_DUPLICATE_ORDER_CONTENT"],
                         f"same order as {src} under a new order_id", src))
    for fld in ["customer_email", "product_sku", "quantity", "customer_name", "unit_price", "order_date"]:
        injected.append((new(**{fld: ""}), ["E_MISSING_FIELD"], f"{fld} left empty", None))
    for q in ["0", "-3", "101", "250"]:
        injected.append((new(quantity=q), ["E_INVALID_QUANTITY"], f"quantity {q} outside 1-100", None))
    for q in ["2.5", "three"]:
        injected.append((new(quantity=q), ["E_INVALID_TYPE"], f"quantity '{q}' is not a whole number", None))
    for p in ["0.00", "-15.00", "5000.01", "19.999"]:
        injected.append((new(unit_price=p), ["E_INVALID_PRICE"], f"unit_price {p} invalid", None))
    injected.append((new(unit_price="12,50"), ["E_INVALID_TYPE"], "unit_price uses a decimal comma", None))
    for e in ["anna.kamau@", "no-at-sign.example.com", "x@example", "a..b@example.com", "space in@example.com"]:
        injected.append((new(customer_email=e), ["E_INVALID_EMAIL"], f"email '{e}' malformed", None))
    injected.append((new(order_date="2031-01-15"), ["E_FUTURE_DATE"], "order date in the future", None))
    injected.append((new(order_date="2026-02-30"), ["E_INVALID_DATE"], "30 February does not exist", None))
    injected.append((new(order_date="15/03/2026"), ["E_INVALID_DATE"], "date not in YYYY-MM-DD format", None))
    injected.append((new(order_date="2023-12-31"), ["E_DATE_TOO_OLD"], "order date before 2024-01-01", None))
    injected.append((new(currency="JPY"), ["E_UNSUPPORTED_CURRENCY"], "currency not accepted", None))
    injected.append((new(currency="EURO"), ["E_INVALID_CURRENCY_FORMAT"], "currency not a 3-letter code", None))
    injected.append((new(country="JP"), ["E_UNSUPPORTED_COUNTRY"], "country not served", None))
    injected.append((new(product_sku="TAB-9999"), ["E_UNKNOWN_SKU"], "SKU not in catalogue", None))
    injected.append((new(product_sku="keyboard"), ["E_INVALID_SKU_FORMAT"], "SKU not in ABC-1234 format", None))
    injected.append((new(product_sku="LAP-3001", quantity="20", unit_price="1499.00"), ["E_ORDER_TOTAL_LIMIT"],
                     "order total 29980.00 above 25000.00", None))
    injected.append((new(order_id="ORD-12"), ["E_INVALID_ORDER_ID"], "order_id not in ORD-000000 format", None))
    injected.append((new(customer_email="", quantity="0"), ["E_MISSING_FIELD", "E_INVALID_QUANTITY"],
                     "two problems: empty email and quantity 0", None))
    # Note: the missing-email row fails schema validation, so the quantity rule is never evaluated.
    injected[-1] = (injected[-1][0], ["E_MISSING_FIELD"], "empty email and quantity 0 (schema error stops rule checks)", None)
    injected.append((new(quantity="abc", unit_price="free"), ["E_INVALID_TYPE", "E_INVALID_TYPE"],
                     "two type errors on one row: quantity and unit_price", None))
    malformed = new()
    injected.append((malformed, ["E_MALFORMED_ROW"], "row has one value more than the header", None))

    # Place injected rows at seeded positions, always after their original.
    rows: list[dict] = [dict(o, _kind="base") for o in base]
    for row, codes, desc, src in injected:
        lo = next(i for i, r in enumerate(rows) if r["order_id"] == src) + 1 if src else 0
        pos = rng.randint(lo, len(rows))
        rows.insert(pos, dict(row, _kind="injected", _codes=codes, _desc=desc, _malformed=row is malformed))

    # API failure scenarios on base orders that are not copied by an injected row
    copied = {"ORD-000007", "ORD-000033", "ORD-000058", "ORD-000101", "ORD-000140",
              "ORD-000015", "ORD-000072", "ORD-000096", "ORD-000123"}
    candidates = [o["order_id"] for o in base if o["order_id"] not in copied]
    picks = rng.sample(candidates, 15)
    plan = [
        (["503", "503", "ok"], "succeeded", None, 3, "two HTTP 503s, then accepted"),
        (["503", "503", "ok"], "succeeded", None, 3, "two HTTP 503s, then accepted"),
        (["503", "503", "ok"], "succeeded", None, 3, "two HTTP 503s, then accepted"),
        (["500", "ok"], "succeeded", None, 2, "one HTTP 500, then accepted"),
        (["500", "ok"], "succeeded", None, 2, "one HTTP 500, then accepted"),
        (["429", "ok"], "succeeded", None, 2, "rate limited once (429), then accepted"),
        (["drop", "ok"], "succeeded", None, 2, "connection dropped once, then accepted"),
        (["timeout", "ok"], "succeeded", None, 2, "timeout after the API stored the order; retry returns the same confirmation"),
        (["timeout", "ok"], "succeeded", None, 2, "timeout after the API stored the order; retry returns the same confirmation"),
        (["503"], "failed", "E_RETRY_EXHAUSTED", 3, "HTTP 503 on every attempt"),
        (["503"], "failed", "E_RETRY_EXHAUSTED", 3, "HTTP 503 on every attempt"),
        (["timeout"], "failed", "E_RETRY_EXHAUSTED", 3, "times out on every attempt (outcome unknown, needs reconciliation)"),
        (["422"], "failed", "E_API_REJECTED", 1, "HTTP 422 product discontinued: permanent, not retried"),
        (["422"], "failed", "E_API_REJECTED", 1, "HTTP 422 product discontinued: permanent, not retried"),
        (["400"], "failed", "E_API_HTTP_4XX", 1, "HTTP 400: permanent, not retried"),
    ]
    scenarios = {"_comment": "Scripted mock API responses per order_id. See mock_api/server.py for the step names."}
    api_expect = {}
    for oid, (steps, status, code, attempts, desc) in zip(picks, plan, strict=True):
        scenarios[oid] = steps
        api_expect[oid] = (status, code, attempts, desc)

    inp = ROOT / "data" / "input"
    exp = ROOT / "data" / "expected"
    inp.mkdir(parents=True, exist_ok=True)
    exp.mkdir(parents=True, exist_ok=True)

    with open(inp / "orders.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(FIELDS)
        for r in rows:
            vals = [r[f] for f in FIELDS]
            if r.get("_malformed"):
                vals.append("EXTRA-VALUE")
            w.writerow(vals)

    expected_rows = []
    for i, r in enumerate(rows, start=1):
        if r["_kind"] == "injected":
            expected_rows.append({"row_number": i, "order_id": r["order_id"], "expected_status": "rejected",
                                  "expected_codes": ";".join(r["_codes"]), "expected_attempts": 0,
                                  "scenario": r["_desc"]})
        elif r["order_id"] in api_expect:
            status, code, attempts, desc = api_expect[r["order_id"]]
            expected_rows.append({"row_number": i, "order_id": r["order_id"], "expected_status": status,
                                  "expected_codes": code or "", "expected_attempts": attempts, "scenario": desc})
        else:
            expected_rows.append({"row_number": i, "order_id": r["order_id"], "expected_status": "succeeded",
                                  "expected_codes": "", "expected_attempts": 1, "scenario": "valid order"})
    with open(exp / "expected_outcomes.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(expected_rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(expected_rows)

    counts = {s: sum(1 for e in expected_rows if e["expected_status"] == s) for s in ("succeeded", "failed", "rejected")}
    retries = sum(max(0, int(e["expected_attempts"]) - 1) for e in expected_rows)
    summary = {"records": len(rows), **counts, "skipped_already_processed": 0, "retries": retries,
               "api_scenarios": len(api_expect), "injected_rejections": len(injected)}
    (exp / "expected_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (inp / "api_scenarios.json").write_text(json.dumps(scenarios, indent=2) + "\n", encoding="utf-8")

    # A small JSON input showing the JSON format and unexpected data types
    sample = [dict(o, order_id=f"ORD-{300 + k:06d}", quantity=int(o["quantity"]), unit_price=float(o["unit_price"]))
              for k, o in enumerate(rng.sample(base, 10), start=1)]
    sample.append(dict(sample[0], order_id="ORD-000311", quantity=[2], unit_price=True))
    sample.append(dict(sample[1], order_id="ORD-000312", quantity=True, customer_email=12345))
    (inp / "orders_sample.json").write_text(json.dumps({"orders": sample}, indent=2) + "\n", encoding="utf-8")

    edge = inp / "edge_cases"
    edge.mkdir(exist_ok=True)
    header = ",".join(FIELDS)
    good = ",".join(base[0][f] for f in FIELDS)
    (edge / "empty.csv").write_text("", encoding="utf-8")
    (edge / "header_only.csv").write_text(header + "\n", encoding="utf-8")
    (edge / "empty.json").write_text("[]\n", encoding="utf-8")
    (edge / "missing_columns.csv").write_text("order_id,customer_name,quantity\nORD-000001,Ada Test,2\n", encoding="utf-8")
    (edge / "ragged_rows.csv").write_text(
        f"{header}\n{good}\n{good.replace('ORD-000001', 'ORD-000002')},EXTRA\nORD-000003,Short Row\n", encoding="utf-8")
    (edge / "malformed.json").write_text('[{"order_id": "ORD-000001", "quantity": 2,}\n', encoding="utf-8")
    (edge / "wrong_structure.json").write_text('{"data": {"order_id": "ORD-000001"}}\n', encoding="utf-8")
    (edge / "not_objects.json").write_text('[["ORD-000001", 2], "ORD-000002", null]\n', encoding="utf-8")

    print(f"orders.csv: {len(rows)} rows ({len(base)} base, {len(injected)} injected problems)")
    print(f"expected: {summary}")


if __name__ == "__main__":
    main()
