#!/usr/bin/env python3
"""
clean_data.py - re-runnable pandas pipeline: raw tables -> clean tables -> analysis features.

    python src/clean_data.py                                   # cleans data/raw/pos_export/
    python src/clean_data.py --input data/raw/synthetic        # already-clean input: should fix nothing
    python src/clean_data.py --audit                           # also compare with the clean answer key

What it does, in order
----------------------
1. Reads every raw table as TEXT, so no defect is hidden by automatic type guessing.
2. Fixes types       : numbers stored as text ('KES 1,234.50', '10%'), mixed date formats, 0/1 flags written as text.
3. Fixes labels      : inconsistent spellings and cases of categories, counties, payment methods, gender.
4. Removes duplicates: exact duplicate rows, then repeated primary keys.
5. Handles missing   : derives what can be derived (totals from lines), imputes what can be estimated
                       (prices, areas), marks what cannot ("Unknown"), drops only rows that cannot be repaired.
6. Handles outliers  : domain rules (quantity 1 to 50, no future dates) and a robust price-vs-median ratio.
                       Outliers are corrected or flagged, never silently dropped.
7. Checks integrity  : orphan rows, foreign keys, totals that disagree with their lines.
8. Builds features   : calendar, payday, holiday, payment group, margin, CPI join, customer RFM, store-month.

Every step records rows before, rows after and rows affected. Output:
    data/processed/clean/      cleaned tables
    data/processed/features/   analysis-ready tables
    reports/cleaning_log.csv, cleaning_scorecard.csv, cleaning_report.md (+ audit_vs_truth.csv with --audit)
The processed folder is rebuilt from raw every run, so it is safe to delete.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "data" / "raw" / "external"

# ---- rules (documented in the report) ---------------------------------------------------------
YEAR = 2024
QTY_MIN, QTY_MAX = 1, 50           # units on one till line
PRICE_RATIO_HI, PRICE_RATIO_LO = 3.0, 1 / 3   # unit price vs expected price for that product and month
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"]   # dd/mm is the Kenyan convention
AS_OF = pd.Timestamp(f"{YEAR}-12-31")
LEGIT_BLANKS = {"transactions": ["customer_id"], "transaction_lines": ["promo_id"], "promotions": ["anchor_event"]}

LOG = []


def step(table, name, issue, before, after, affected, action, key=""):
    LOG.append(dict(step_no=len(LOG) + 1, table=table, step=name, issue=issue, rows_before=int(before),
                    rows_after=int(after), rows_affected=int(affected), action=action, ledger_key=key))


# ---- helpers -----------------------------------------------------------------------------------
def read_tables(folder):
    names = ["stores", "products", "customers", "promotions", "transactions", "transaction_lines"]
    return {n: pd.read_csv(Path(folder) / f"{n}.csv", dtype=str) for n in names}


def norm_key(x):
    return re.sub(r"[^a-z0-9]", "", str(x).lower().replace("&", "and"))


def canonicalise(s):
    """Map spelling variants to the most frequent spelling. Returns (clean series, rows changed)."""
    tidy = s.str.strip().str.replace(r"\s+", " ", regex=True)
    key = tidy.map(norm_key, na_action="ignore")
    best = tidy.groupby(key).agg(lambda x: x.value_counts().idxmax())
    out = key.map(best)
    changed = int((out.fillna("") != s.fillna("")).sum())
    return out, changed


def parse_dates(s, formats=DATE_FORMATS):
    """Try each format in turn. Returns (datetimes, count parsed by each format)."""
    remaining = s.notna()
    parts, used = [], {}
    for fmt in formats:
        parsed = pd.to_datetime(s.where(remaining), format=fmt, errors="coerce")
        ok = parsed.notna()
        used[fmt] = int(ok.sum())
        remaining = remaining & ~ok
        parts.append(parsed)
    out = parts[0]
    for p in parts[1:]:
        out = out.fillna(p)
    return out, used


def to_num(s):
    """'KES 1,234.50' -> 1234.5 ; '10%' -> 10 ; plain numbers pass through."""
    return pd.to_numeric(s.str.replace(r"[^0-9.\-]", "", regex=True), errors="coerce")


def is_plain_number(s):
    """True where a non-null raw value is already a clean number."""
    return s.dropna().map(lambda v: bool(re.fullmatch(r"-?\d+(\.\d+)?", v.strip()))).reindex(s.index, fill_value=True)


# ---- table cleaners -----------------------------------------------------------------------------
def clean_stores(df, ref):
    n0 = len(df)
    d = df.drop_duplicates().copy()
    step("stores", "Remove exact duplicates", "Whole row repeated", n0, len(d), n0 - len(d), "Dropped repeats", "exact_duplicate_rows")
    d["county_code"] = pd.to_numeric(d["county_code"]).astype(int)
    wrong = d["county"] != d["county_code"].map(ref["county_name"])
    d["county"] = d["county_code"].map(ref["county_name"])
    step("stores", "Standardise county names", "Name differs from the reference name for its county code", len(d), len(d),
         wrong.sum(), "Name set from KNBS county code", "county_name_variant")
    d["opening_date"], used = parse_dates(d["opening_date"])
    step("stores", "Parse opening_date", "Dates not in YYYY-MM-DD", len(d), len(d), used["%d/%m/%Y"] + used["%d-%b-%Y"],
         "Parsed day-first formats to dates", "date_format_dd/mm/YYYY")
    raw_area = d["floor_area_sqm"]
    d["floor_area_sqm"] = to_num(raw_area)
    step("stores", "Parse floor_area_sqm", "Numbers written with a thousands comma", len(d), len(d),
         raw_area.str.contains(",", na=False).sum(), "Stripped commas, converted to number", "number_as_text")
    bad = d["floor_area_sqm"].isna() | (d["floor_area_sqm"] <= 0)
    d["format"], c1 = canonicalise(d["format"])
    d["catchment_type"], c2 = canonicalise(d["catchment_type"])
    med = d.loc[~bad].groupby("format")["floor_area_sqm"].median()
    d.loc[bad, "floor_area_sqm"] = d.loc[bad, "format"].map(med)
    step("stores", "Fix impossible floor area", "Area of 0 or blank", len(d), len(d), bad.sum(),
         "Replaced with the median area of stores of the same format", "invalid_zero_area")
    d["floor_area_sqm"] = d["floor_area_sqm"].round().astype(int)
    d["price_level_index"] = pd.to_numeric(d["price_level_index"])
    return d.reset_index(drop=True)


def clean_products(df):
    n0 = len(df)
    d = df.drop_duplicates().copy()
    step("products", "Remove exact duplicates", "Whole row repeated", n0, len(d), n0 - len(d), "Dropped repeats", "exact_duplicate_rows")
    n1 = len(d)
    d = d.drop_duplicates("product_id")
    step("products", "Remove repeated product_id", "Same key, different values", n1, len(d), n1 - len(d), "Kept first")
    d["category"], c1 = canonicalise(d["category"])
    step("products", "Standardise category labels", "Case, spacing or '&'/'and' differences", len(d), len(d), c1,
         "Mapped to the most frequent spelling", "category_label_variant")
    d["unit_size"], c2 = canonicalise(d["unit_size"])
    step("products", "Standardise unit_size", "Upper/lower case differences", len(d), len(d), c2,
         "Mapped to the most frequent spelling", "unit_size_case_variant")
    for col in ["base_price_kes", "base_cost_kes"]:
        d[col] = to_num(d[col])
    missing = d["base_price_kes"].isna()
    item = pd.Series([n[len(b) + 1:] if n.startswith(b + " ") else n for n, b in zip(d["product_name"], d["brand"])], index=d.index)
    est = d.groupby(item)["base_price_kes"].transform("median")
    est = est.fillna(d.groupby("category")["base_price_kes"].transform("median"))
    d.loc[missing, "base_price_kes"] = est[missing].round()
    step("products", "Impute missing base price", "Blank price", len(d), len(d), missing.sum(),
         "Median price of the same item and size across brands (approximate)", "missing_base_price")
    d["sku"], d["product_name"] = d["sku"].str.strip(), d["product_name"].str.strip()
    return d.reset_index(drop=True)


def clean_customers(df, ref):
    n0 = len(df)
    d = df.drop_duplicates().copy()
    step("customers", "Remove exact duplicates", "Whole row repeated", n0, len(d), n0 - len(d), "Dropped repeats", "exact_duplicate_rows")
    n1 = len(d)
    d = d.drop_duplicates("customer_id")
    step("customers", "Remove repeated customer_id", "Same key, different values", n1, len(d), n1 - len(d), "Kept first")
    g = d["gender"].str.strip().str.lower().map({"f": "F", "female": "F", "m": "M", "male": "M", "unspecified": "Unspecified"})
    bad = (d["gender"] != g).sum()
    d["gender"] = g.fillna("Unspecified")
    step("customers", "Standardise gender", "female/Male/f/m and spacing variants", len(d), len(d), bad, "Mapped to F, M or Unspecified", "gender_label_variant")
    flag = d["loyalty_member"].str.strip().str.lower().map({"1": 1, "y": 1, "yes": 1, "true": 1, "0": 0, "n": 0, "no": 0, "false": 0})
    text = (~d["loyalty_member"].isin(["0", "1"])).sum()
    d["loyalty_member"] = flag.fillna(0).astype(int)
    step("customers", "Convert loyalty flag to 0/1", "Yes/No/Y/N/True/False text", len(d), len(d), text, "Mapped to integer 0/1", "loyalty_flag_as_text")
    d["age_band"], c = canonicalise(d["age_band"])
    step("customers", "Standardise age_band", "En dash instead of hyphen", len(d), len(d), c, "Mapped to the most frequent spelling", "age_band_en_dash")
    d["home_county_code"] = pd.to_numeric(d["home_county_code"]).astype(int)
    wrong = (d["home_county"] != d["home_county_code"].map(ref["county_name"])).sum()
    d["home_county"] = d["home_county_code"].map(ref["county_name"])
    step("customers", "Standardise home_county", "Case or trailing-space variants", len(d), len(d), wrong, "Name set from KNBS county code", "county_name_variant")
    d["registration_date"], used = parse_dates(d["registration_date"])
    step("customers", "Parse registration_date", "Dates not in YYYY-MM-DD", len(d), len(d), used["%d/%m/%Y"] + used["%d-%b-%Y"],
         "Parsed day-first format to dates", "date_format_dd/mm/YYYY")
    future = d["registration_date"] > AS_OF
    d.loc[future, "registration_date"] = pd.NaT
    step("customers", "Invalidate future registration dates", f"Registration after {AS_OF:%d %b %Y}", len(d), len(d), future.sum(),
         "Set to missing (true date unknown)", "future_registration_date")
    return d.reset_index(drop=True)


def clean_promotions(df):
    d = df.copy()
    n = len(d)
    raw = d["discount_pct"]
    d["discount_pct"] = to_num(raw)
    step("promotions", "Parse discount_pct", "Percent signs in numbers", n, n, raw.str.contains("%", na=False).sum(), "Stripped %, converted to number", "percent_as_text")
    d["start_date"], _ = parse_dates(d["start_date"])
    d["end_date"], _ = parse_dates(d["end_date"])
    swap = d["start_date"] > d["end_date"]
    d.loc[swap, ["start_date", "end_date"]] = d.loc[swap, ["end_date", "start_date"]].values
    step("promotions", "Fix reversed dates", "Start date after end date", n, n, swap.sum(), "Swapped start and end", "start_after_end")
    d["loyalty_only"] = pd.to_numeric(d["loyalty_only"]).astype(int)
    return d


def clean_transactions(df, stores, customers):
    n0 = len(df)
    d = df.drop_duplicates().copy()
    step("transactions", "Remove exact duplicates", "Whole row repeated (batch re-send)", n0, len(d), n0 - len(d), "Dropped repeats", "exact_duplicate_rows")
    n1 = len(d)
    d = d.drop_duplicates("transaction_id")
    step("transactions", "Remove repeated transaction_id", "Same key, different values", n1, len(d), n1 - len(d), "Kept first")

    parsed, used = parse_dates(d["transaction_date"])
    step("transactions", "Parse transaction_date (dd/mm/YYYY)", "Dates written day/month/year", len(d), len(d), used["%d/%m/%Y"], "Parsed with day-first format", "date_format_dd/mm/YYYY")
    step("transactions", "Parse transaction_date (dd-Mon-YYYY)", "Dates written like 05-Mar-2024", len(d), len(d), used["%d-%b-%Y"], "Parsed with month-name format", "date_format_dd-Mon-YYYY")
    swap_year = parsed.dt.year.map(lambda y: int(str(y)[:2] + str(y)[3] + str(y)[2]) if pd.notna(y) else -1)
    typo = parsed.notna() & (parsed.dt.year != YEAR) & (swap_year == YEAR)
    fixed = pd.to_datetime(parsed[typo].dt.strftime(f"{YEAR}-%m-%d"))
    parsed = parsed.where(~typo)
    parsed.loc[fixed.index] = fixed
    step("transactions", "Fix year typos", f"Year not {YEAR} but {YEAR} with two digits swapped", len(d), len(d), typo.sum(),
         "Year corrected", "year_typo_2042")
    d["transaction_date"] = parsed
    bad_date = d["transaction_date"].isna() | (d["transaction_date"].dt.year != YEAR)
    n2 = len(d)
    d = d.loc[~bad_date]
    step("transactions", "Drop undatable rows", f"Date missing, unparseable or outside {YEAR} after fixes", n2, len(d), bad_date.sum(), "Dropped")

    missing_time = d["transaction_time"].isna()
    step("transactions", "Flag missing transaction_time", "Time blank", len(d), len(d), missing_time.sum(),
         "Left missing; daypart set to 'Unknown'", "missing_time")
    d["time_missing"] = missing_time.astype(int)

    money_text = d[["gross_kes", "discount_kes", "net_kes"]].apply(lambda c: c.str.contains("KES", na=False)).any(axis=1)
    for col in ["gross_kes", "discount_kes", "net_kes"]:
        d[col] = to_num(d[col])
    step("transactions", "Parse money columns", "Amounts written like 'KES 1,234.50'", len(d), len(d), money_text.sum(), "Stripped text, converted to number", "amount_as_text")

    raw_pay = d["payment_method"]
    pay = raw_pay.map(lambda v: {"cash": "Cash", "mpesa": "M-Pesa", "airtelmoney": "Airtel Money", "card": "Card"}.get(norm_key(v), "Unknown") if pd.notna(v) else "Unknown")
    variant = raw_pay.notna() & (raw_pay != pay)
    step("transactions", "Standardise payment_method", "Spelling and case variants", len(d), len(d), variant.sum(), "Mapped to Cash, M-Pesa, Airtel Money, Card", "payment_label_variant")
    step("transactions", "Flag missing payment_method", "Payment method blank", len(d), len(d), raw_pay.isna().sum(),
         "Set to 'Unknown' (not guessed)", "missing_payment_method")
    d["payment_method"] = pay

    no_store = d["store_id"].isna()
    n3 = len(d)
    d = d.loc[~no_store]
    step("transactions", "Drop rows with no store", "store_id blank, cannot be repaired", n3, len(d), no_store.sum(), "Dropped (their lines become orphans)", "missing_store_id")
    unknown_store = ~d["store_id"].isin(stores["store_id"])
    n4 = len(d)
    d = d.loc[~unknown_store]
    step("transactions", "Check store foreign key", "store_id not in stores", n4, len(d), unknown_store.sum(), "Dropped")
    unknown_cust = d["customer_id"].notna() & ~d["customer_id"].isin(customers["customer_id"])
    d.loc[unknown_cust, "customer_id"] = np.nan
    step("transactions", "Check customer foreign key", "customer_id not in customers (blank = walk-in, kept)", len(d), len(d), unknown_cust.sum(), "Set to blank")
    d["n_lines"] = pd.to_numeric(d["n_lines"]).astype(int)
    return d.reset_index(drop=True)


def clean_lines(df, txns, raw_txn_ids, products, stores, promos):
    n0 = len(df)
    d = df.drop_duplicates().copy()
    step("transaction_lines", "Remove exact duplicates", "Whole row repeated", n0, len(d), n0 - len(d), "Dropped repeats", "exact_duplicate_rows")
    n1 = len(d)
    d = d.drop_duplicates("line_id")
    step("transaction_lines", "Remove repeated line_id", "Same key, different values", n1, len(d), n1 - len(d), "Kept first")

    orphan = ~d["transaction_id"].isin(txns["transaction_id"])
    never = orphan & ~d["transaction_id"].isin(raw_txn_ids)
    n2 = len(d)
    d = d.loc[~orphan]
    step("transaction_lines", "Drop orphan lines (id never existed)", "transaction_id not in the transactions file", n2, n2 - never.sum(), never.sum(), "Dropped", "orphan_lines")
    step("transaction_lines", "Drop orphan lines (parent transaction removed)", "Parent transaction was dropped as unrepairable", n2 - never.sum(), len(d), (orphan & ~never).sum(), "Dropped")
    no_prod = ~d["product_id"].isin(products["product_id"])
    n3 = len(d)
    d = d.loc[~no_prod]
    step("transaction_lines", "Check product foreign key", "product_id not in products", n3, len(d), no_prod.sum(), "Dropped")

    pct_text = d["discount_pct"].str.contains("%", na=False)
    raw_net = to_num(d["line_net_kes"])
    for col in ["quantity", "unit_price_kes", "unit_cost_kes", "discount_pct", "discount_kes"]:
        d[col] = to_num(d[col])
    d["line_net_kes"] = raw_net
    step("transaction_lines", "Parse discount_pct", "Percent signs in numbers", len(d), len(d), pct_text.sum(), "Stripped %, converted to number", "percent_as_text")
    promo_raw = d["promo_id"]
    d["promo_id"] = promo_raw.str.strip().str.upper()
    step("transaction_lines", "Standardise promo_id", "Lower-case ids", len(d), len(d), (promo_raw.notna() & (promo_raw != d["promo_id"])).sum(), "Upper-cased", "promo_id_lower_case")
    bad_promo = d["promo_id"].notna() & ~d["promo_id"].isin(promos["promo_id"])
    d.loc[bad_promo, "promo_id"] = np.nan
    step("transaction_lines", "Check promotion foreign key", "promo_id not in promotions (blank = no promotion, kept)", len(d), len(d), bad_promo.sum(), "Set to blank")

    cat = d["product_id"].map(products.set_index("product_id")["category"])
    low = d["quantity"] < QTY_MIN
    high = d["quantity"] > QTY_MAX
    valid_q = ~(low | high | d["quantity"].isna())
    med_q = d.loc[valid_q].groupby(cat[valid_q])["quantity"].median().round()
    d["qty_fixed"] = (low | high).astype(int)
    d.loc[low | high, "quantity"] = cat[low | high].map(med_q)
    step("transaction_lines", "Fix quantity above the limit", f"Quantity above {QTY_MAX}", len(d), len(d), high.sum(), "Replaced with the median quantity of the category", "quantity_outlier_high")
    step("transaction_lines", "Fix quantity of zero or below", "Quantity 0 or negative (no returns table exists)", len(d), len(d), low.sum(), "Replaced with the median quantity of the category", "quantity_zero_or_negative")
    d["quantity"] = d["quantity"].astype(int)

    # expected price = product-month median of (price / store price level), scaled back to the store
    t = txns.set_index("transaction_id")
    d["store_id"] = d["transaction_id"].map(t["store_id"])
    d["month"] = d["transaction_id"].map(t["transaction_date"]).dt.month
    d["level"] = d["store_id"].map(stores.set_index("store_id")["price_level_index"])
    norm = d["unit_price_kes"] / d["level"]
    med_pm = norm.groupby([d["product_id"], d["month"]]).transform("median")
    med_p = norm.groupby(d["product_id"]).transform("median")
    expected = med_pm.fillna(med_p) * d["level"]
    ratio = d["unit_price_kes"] / expected
    missing_p = d["unit_price_kes"].isna()
    out_p = ~missing_p & ((ratio > PRICE_RATIO_HI) | (ratio < PRICE_RATIO_LO))
    d["price_fixed"] = (missing_p | out_p).astype(int)
    d.loc[missing_p | out_p, "unit_price_kes"] = expected[missing_p | out_p].round()
    step("transaction_lines", "Impute missing unit_price", "Price blank", len(d), len(d), missing_p.sum(),
         "Median price of that product in that month, scaled to the store (approximate)", "missing_unit_price")
    step("transaction_lines", "Correct price outliers", f"Price more than {PRICE_RATIO_HI:.0f}x (or under 1/3) the expected price", len(d), len(d), out_p.sum(),
         "Replaced with the expected price", "price_outlier_x100")

    gross = d["quantity"] * d["unit_price_kes"]
    new_disc = (gross * d["discount_pct"] / 100).round(2)
    new_net = (gross - new_disc).round(2)
    stale = (~d["price_fixed"].astype(bool)) & (~d["qty_fixed"].astype(bool)) & ((raw_net - new_net).abs() > 0.01)
    d["discount_kes"], d["line_net_kes"] = new_disc, new_net
    step("transaction_lines", "Recompute line totals", "Stored line_net disagrees with quantity x price - discount", len(d), len(d), stale.sum(),
         "Recomputed from quantity, price and discount % (rows with a corrected price or quantity are recomputed too)", "stale_line_total")
    return d.drop(columns=["store_id", "month", "level"]).reset_index(drop=True)


def reconcile_transactions(txns, lines):
    d = txns.copy()
    g = lines.assign(gross=lines["quantity"] * lines["unit_price_kes"]).groupby("transaction_id").agg(
        gross=("gross", "sum"), disc=("discount_kes", "sum"), net=("line_net_kes", "sum"), n=("line_id", "count"))
    d = d.join(g, on="transaction_id")
    has = d["n"].notna()
    missing_net = d["net_kes"].isna()
    negative = d["net_kes"] < 0
    other = has & ~missing_net & ~negative & ((d["net_kes"] - d["net"]).abs() > 0.05)
    step("transactions", "Fill missing net_kes from lines", "net_kes blank", len(d), len(d), missing_net.sum(), "Derived as the sum of line totals", "missing_net")
    step("transactions", "Fix negative net_kes", "Amount stored with a minus sign", len(d), len(d), negative.sum(), "Derived as the sum of line totals", "negative_net")
    step("transactions", "Reconcile totals with lines", "Stored net differs from the sum of its lines (mostly after line corrections)", len(d), len(d), other.sum(),
         "Totals and n_lines rebuilt from the cleaned lines")
    d.loc[has, "gross_kes"] = d.loc[has, "gross"].round(2)
    d.loc[has, "discount_kes"] = d.loc[has, "disc"].round(2)
    d.loc[has, "net_kes"] = d.loc[has, "net"].round(2)
    d.loc[has, "n_lines"] = d.loc[has, "n"].astype(int)
    step("transactions", "Check every transaction has lines", "Transactions with no surviving lines (kept with stored totals)", len(d), len(d), (~has).sum(), "Flagged only")
    return d.drop(columns=["gross", "disc", "net", "n"])


# ---- features -----------------------------------------------------------------------------------
def build_features(c, ref):
    st, pr, cu, tx, ln = c["stores"], c["products"], c["customers"], c["transactions"], c["transaction_lines"]
    cpi, cpi_div, hol, usage, pop = ref["cpi"], ref["cpi_div"], ref["holidays"], ref["usage"], ref["pop"]

    # lines
    f = ln.merge(pr[["product_id", "category", "brand", "base_price_kes", "cpi_division"]], on="product_id", how="left")
    f = f.merge(tx[["transaction_id", "store_id", "transaction_date"]], on="transaction_id", how="left")
    f["year_month"] = f["transaction_date"].dt.strftime("%Y-%m")
    f["line_gross_kes"] = f["quantity"] * f["unit_price_kes"]
    f["line_cost_kes"] = (f["quantity"] * f["unit_cost_kes"]).round(2)
    f["line_margin_kes"] = (f["line_net_kes"] - f["line_cost_kes"]).round(2)
    f["price_vs_base"] = (f["unit_price_kes"] / f["base_price_kes"]).round(4)
    f["is_promo_line"] = f["promo_id"].notna().astype(int)
    f = f.merge(cpi_div[["month", "coicop_division", "mom_change_pct", "yoy_change_pct"]].rename(
        columns={"month": "year_month", "coicop_division": "cpi_division", "mom_change_pct": "division_mom_pct", "yoy_change_pct": "division_yoy_pct"}),
        on=["year_month", "cpi_division"], how="left")
    f = f.merge(st[["store_id", "county", "format"]], on="store_id", how="left")

    # transactions
    agg = f.groupby("transaction_id").agg(units=("quantity", "sum"), cost_kes=("line_cost_kes", "sum"), promo_lines=("is_promo_line", "sum"))
    t = tx.join(agg, on="transaction_id")
    t["margin_kes"] = (t["net_kes"] - t["cost_kes"]).round(2)
    t["margin_pct"] = (t["margin_kes"] / t["net_kes"]).round(4)
    t["discount_rate"] = (t["discount_kes"] / t["gross_kes"]).round(4)
    t["has_promo"] = (t["promo_lines"] > 0).astype(int)
    t["year_month"] = t["transaction_date"].dt.strftime("%Y-%m")
    t["month"] = t["transaction_date"].dt.month
    t["weekday"] = t["transaction_date"].dt.day_name()
    t["is_weekend"] = t["transaction_date"].dt.dayofweek.isin([5, 6]).astype(int)
    t["is_payday_period"] = ((t["transaction_date"].dt.day >= 25) | (t["transaction_date"].dt.day <= 2)).astype(int)
    hol = hol.assign(date=pd.to_datetime(hol["date"]))
    t = t.merge(hol[["date", "holiday_name"]].rename(columns={"date": "transaction_date"}), on="transaction_date", how="left")
    t["is_public_holiday"] = t["holiday_name"].notna().astype(int)
    hour = pd.to_numeric(t["transaction_time"].str[:2], errors="coerce")
    t["hour"] = hour
    t["daypart"] = pd.cut(hour, [-1, 11, 16, 24], labels=["Morning", "Afternoon", "Evening"]).astype(object).where(hour.notna(), "Unknown")
    t["payment_group"] = t["payment_method"].map({"Cash": "Cash", "M-Pesa": "Mobile money", "Airtel Money": "Mobile money", "Card": "Card"}).fillna("Unknown")
    t["is_digital_payment"] = t["payment_group"].isin(["Mobile money", "Card"]).astype(int)
    t["is_walk_in"] = t["customer_id"].isna().astype(int)
    t = t.merge(cu[["customer_id", "loyalty_member"]], on="customer_id", how="left")
    t["customer_segment"] = np.where(t["is_walk_in"] == 1, "Walk-in", np.where(t["loyalty_member"] == 1, "Loyalty member", "Registered non-member"))
    t = t.merge(st[["store_id", "county_code", "county", "format", "catchment_type", "floor_area_sqm"]], on="store_id", how="left")
    t = t.merge(cpi[["month", "cpi_overall", "yoy_inflation_pct"]].rename(columns={"month": "year_month"}), on="year_month", how="left")
    cutoff = t["net_kes"].quantile(0.999)
    t["is_high_value_basket"] = (t["net_kes"] > cutoff).astype(int)
    t["txn_datetime"] = pd.to_datetime(t["transaction_date"].dt.strftime("%Y-%m-%d") + " " + t["transaction_time"].fillna("00:00:00"))
    t = t.merge(usage[["county", "mobile_money_usage_pct"]], on="county", how="left")

    # customers
    linked = t[t["is_walk_in"] == 0]
    cf = linked.groupby("customer_id").agg(
        n_visits=("transaction_id", "count"), total_net_kes=("net_kes", "sum"), avg_basket_kes=("net_kes", "mean"), total_units=("units", "sum"),
        first_purchase=("transaction_date", "min"), last_purchase=("transaction_date", "max"), active_months=("year_month", "nunique"),
        n_stores=("store_id", "nunique"), digital_share=("is_digital_payment", "mean"))
    c_out = cu.join(cf, on="customer_id")
    for col in ["n_visits", "total_net_kes", "total_units", "active_months", "n_stores"]:
        c_out[col] = c_out[col].fillna(0)
    c_out["recency_days"] = (AS_OF - c_out["last_purchase"]).dt.days
    act = c_out["n_visits"] > 0
    q = lambda s, rev=False: (pd.qcut(s.rank(method="first"), 5, labels=False) + 1).pipe(lambda x: 6 - x if rev else x)
    c_out.loc[act, "r_score"] = q(c_out.loc[act, "recency_days"], rev=True)
    c_out.loc[act, "f_score"] = q(c_out.loc[act, "n_visits"])
    c_out.loc[act, "m_score"] = q(c_out.loc[act, "total_net_kes"])
    c_out["rfm_score"] = c_out[["r_score", "f_score", "m_score"]].sum(axis=1, min_count=3)
    cut = c_out.loc[act, "total_net_kes"].quantile(0.8)
    c_out["top20_spender"] = (c_out["total_net_kes"] >= cut).astype(int)

    # store-month
    sm = t.groupby(["store_id", "year_month"]).agg(
        net_sales_kes=("net_kes", "sum"), transactions=("transaction_id", "count"), units=("units", "sum"), margin_kes=("margin_kes", "sum"),
        avg_basket_kes=("net_kes", "mean"), discount_kes=("discount_kes", "sum"), gross_kes=("gross_kes", "sum"),
        digital_share=("is_digital_payment", "mean"), cash_share=("payment_group", lambda s: (s == "Cash").mean())).reset_index()
    sm["margin_pct"] = sm["margin_kes"] / sm["net_sales_kes"]
    sm["discount_rate"] = sm["discount_kes"] / sm["gross_kes"]
    sm = sm.merge(st[["store_id", "store_name", "county", "format", "catchment_type", "floor_area_sqm"]], on="store_id", how="left")
    sm["sales_per_sqm"] = sm["net_sales_kes"] / sm["floor_area_sqm"]
    sm = sm.merge(cpi[["month", "cpi_overall", "yoy_inflation_pct"]].rename(columns={"month": "year_month"}), on="year_month", how="left")

    # county summary
    cs = t.groupby("county").agg(stores=("store_id", "nunique"), net_sales_kes=("net_kes", "sum"), transactions=("transaction_id", "count"),
                                 digital_share=("is_digital_payment", "mean")).reset_index()
    cs = pop[["county", "population_total"]].merge(cs, on="county", how="left").merge(usage, on="county", how="left")
    cs["sales_per_1000_residents_kes"] = cs["net_sales_kes"] / cs["population_total"] * 1000
    cs["has_store"] = cs["stores"].notna().astype(int)
    return {"fact_transactions": t, "fact_lines": f, "customer_features": c_out, "store_month": sm, "county_summary": cs}


# ---- reference data ------------------------------------------------------------------------------
def load_reference():
    pop = pd.read_csv(EXT / "county_population_2019.csv")
    return {"pop": pop, "county_name": pop.set_index("county_code")["county"],
            "cpi": pd.read_csv(EXT / "cpi_monthly_2024.csv"), "cpi_div": pd.read_csv(EXT / "cpi_by_division_2024.csv"),
            "holidays": pd.read_csv(EXT / "public_holidays_2024.csv"),
            "usage": pd.read_csv(EXT / "payment_mix_by_county.csv")[["county", "bank_usage_pct", "bank_usage_excl_mobile_bank_pct", "mobile_money_usage_pct"]]}


# ---- scorecard: before vs after -----------------------------------------------------------------
SCHEMA = {  # numeric columns, date columns, label column(s), legit-blank columns
    "stores": (["floor_area_sqm", "price_level_index", "county_code"], ["opening_date"], ["county", "format", "catchment_type"]),
    "products": (["base_price_kes", "base_cost_kes"], [], ["category", "unit_size"]),
    "customers": (["loyalty_member", "home_county_code"], ["registration_date"], ["gender", "age_band", "home_county"]),
    "promotions": (["discount_pct", "loyalty_only"], ["start_date", "end_date"], []),
    "transactions": (["gross_kes", "discount_kes", "net_kes", "n_lines"], ["transaction_date"], ["payment_method"]),
    "transaction_lines": (["quantity", "unit_price_kes", "unit_cost_kes", "discount_pct", "discount_kes", "line_net_kes"], [], ["promo_id"]),
}


def scorecard(raw, clean):
    rows = []
    for t, (num, dates, labels) in SCHEMA.items():
        r, c = raw[t], clean[t]
        blank = [x for x in LEGIT_BLANKS.get(t, []) if x in r.columns]
        miss = lambda df: int(df.drop(columns=[x for x in blank if x in df.columns]).isna().sum().sum())
        bad_num = lambda df: sum(int((~is_plain_number(df[x])).sum()) if df[x].dtype == object or str(df[x].dtype).startswith(("str", "string")) else 0 for x in num)
        bad_date = lambda df: sum(int((~df[x].dropna().astype(str).str.fullmatch(r"\d{4}-\d{2}-\d{2}")).sum()) for x in dates) if dates else 0
        add = lambda m, b, a: rows.append(dict(table=t, metric=m, before=b, after=a))
        add("Rows", len(r), len(c))
        add("Exact duplicate rows", int(r.duplicated().sum()), int(c.duplicated().sum()))
        add("Missing values (excluding legitimate blanks)", miss(r), miss(c))
        add("Numeric cells stored as text", bad_num(r), bad_num(c))
        add("Date cells not in YYYY-MM-DD", bad_date(r), 0 if all(str(c[x].dtype).startswith("datetime") for x in dates) else bad_date(c))
        for lab in labels:
            if lab in r.columns and lab != "promo_id":
                add(f"Distinct spellings in {lab}", int(r[lab].nunique()), int(c[lab].nunique()))
    # rule-based invalids
    tl, tc = raw["transaction_lines"], clean["transaction_lines"]
    q = to_num(tl["quantity"])
    add = lambda t, m, b, a: rows.append(dict(table=t, metric=m, before=b, after=a))
    add("transaction_lines", f"Quantity outside {QTY_MIN}-{QTY_MAX}", int(((q < QTY_MIN) | (q > QTY_MAX)).sum()), int(((tc["quantity"] < QTY_MIN) | (tc["quantity"] > QTY_MAX)).sum()))
    add("transaction_lines", "Rows whose line_net disagrees with quantity x price - discount",
        int(((to_num(tl["line_net_kes"]) - (q * to_num(tl["unit_price_kes"]) * (1 - to_num(tl["discount_pct"]) / 100))).abs() > 0.05).sum()),
        int(((tc["line_net_kes"] - (tc["quantity"] * tc["unit_price_kes"] - tc["discount_kes"])).abs() > 0.05).sum()))
    xr, xc = raw["transactions"], clean["transactions"]
    add("transactions", "Net amount negative", int((to_num(xr["net_kes"]) < 0).sum()), int((xc["net_kes"] < 0).sum()))
    d_raw = pd.to_datetime(xr["transaction_date"], format="%Y-%m-%d", errors="coerce")
    add("transactions", f"ISO dates outside {YEAR} (year typos)", int((d_raw.notna() & (d_raw.dt.year != YEAR)).sum()), int((xc["transaction_date"].dt.year != YEAR).sum()))
    add("transactions", "Orphan lines (no matching transaction)", int((~tl["transaction_id"].isin(xr["transaction_id"])).sum()),
        int((~tc["transaction_id"].isin(xc["transaction_id"])).sum()))
    return pd.DataFrame(rows)


# ---- audit against the clean answer key ----------------------------------------------------------
def audit(clean, truth_dir):
    t = read_tables(truth_dir)
    out = []

    def cmp(table, metric, a, b, key, col, tol=None, note=""):
        m = a[[key, col]].merge(b[[key, col]], on=key, suffixes=("_c", "_t"))
        x, y = m[col + "_c"], m[col + "_t"]
        if tol is None:
            ok = (x.astype(str) == y.astype(str)) | (x.isna() & y.isna())
        else:
            ok = (pd.to_numeric(x) - pd.to_numeric(y)).abs() <= tol
        out.append(dict(table=table, metric=metric, rows_compared=len(m), rows_matching=int(ok.sum()), match_pct=round(100 * ok.mean(), 2), note=note))

    tt = t["transactions"].assign(transaction_date=lambda d: pd.to_datetime(d["transaction_date"]))
    tn = tt.assign(net_kes=lambda d: pd.to_numeric(d["net_kes"]))
    cx = clean["transactions"]
    cmp("transactions", "transaction_date equals the truth", cx, tt, "transaction_id", "transaction_date")
    cmp("transactions", "net_kes within 0.05 KES of the truth", cx, tn, "transaction_id", "net_kes", 0.05)
    known = cx[cx["payment_method"] != "Unknown"]
    cmp("transactions", "payment_method equals the truth (excluding 'Unknown')", known, tt, "transaction_id", "payment_method")
    lines_t = t["transaction_lines"].astype({"quantity": float, "unit_price_kes": float, "line_net_kes": float})
    cl = clean["transaction_lines"]
    cmp("transaction_lines", "quantity equals the truth", cl, lines_t, "line_id", "quantity", 0)
    cmp("transaction_lines", "unit_price within 1 KES of the truth", cl, lines_t, "line_id", "unit_price_kes", 1.0)
    cmp("transaction_lines", "line_net within 1 KES of the truth", cl, lines_t, "line_id", "line_net_kes", 1.0)
    cl2 = cl.assign(line_id=cl["line_id"].astype(str)); lt2 = lines_t.assign(line_id=lines_t["line_id"].astype(str))
    cu_t = t["customers"].assign(loyalty_member=lambda d: pd.to_numeric(d["loyalty_member"]))
    for col in ["gender", "age_band", "home_county", "loyalty_member"]:
        cmp("customers", f"{col} equals the truth", clean["customers"], cu_t, "customer_id", col)
    pr_t = t["products"].assign(base_price_kes=lambda d: pd.to_numeric(d["base_price_kes"]))
    cmp("products", "category equals the truth", clean["products"], pr_t, "product_id", "category")
    cmp("products", "base_price within 5 KES of the truth (incl. imputed)", clean["products"], pr_t, "product_id", "base_price_kes", 5.0)
    st_t = t["stores"].assign(floor_area_sqm=lambda d: pd.to_numeric(d["floor_area_sqm"]))
    cmp("stores", "floor_area within 600 sqm of the truth (incl. imputed)", clean["stores"], st_t, "store_id", "floor_area_sqm", 600)
    # coverage: rows of the truth that the pipeline could not keep
    out.append(dict(table="transactions", metric="Coverage: truth transactions kept in the clean table", rows_compared=len(tt),
                    rows_matching=len(tt) - int((~tt["transaction_id"].isin(cx["transaction_id"])).sum()),
                    match_pct=round(100 * tt["transaction_id"].isin(cx["transaction_id"]).mean(), 3), note="Unrepairable: store_id blank"))
    out.append(dict(table="transaction_lines", metric="Coverage: truth lines kept in the clean table", rows_compared=len(lines_t),
                    rows_matching=int(lines_t["line_id"].astype(str).isin(cl["line_id"].astype(str)).sum()),
                    match_pct=round(100 * lines_t["line_id"].astype(str).isin(cl["line_id"].astype(str)).mean(), 3),
                    note="Lines of the unrepairable transactions"))
    return pd.DataFrame(out)


# ---- report --------------------------------------------------------------------------------------
def md_table(df):
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(f"{v:,}" if isinstance(v, (int, np.integer)) else str(v) for v in r) + " |")
    return "\n".join(lines)


def write_report(path, log, sc, input_dir, ledger, aud):
    parts = [f"# Cleaning report\n\nInput: `{input_dir}`. Every figure below is produced by `src/clean_data.py` on this run.\n"]
    parts.append("## 1. Before and after, by table\n\nCounts of problems in the raw tables and in the cleaned tables.\n")
    for t in SCHEMA:
        parts.append(f"**{t}**\n\n" + md_table(sc[sc["table"] == t][["metric", "before", "after"]]) + "\n")
    parts.append("How to read this: text and date counts are cells, not rows (a transaction with three text amounts counts 3). "
                 "Missing values can go up when an impossible value is replaced by a blank (for example future registration dates), "
                 "and blank payment methods become the label 'Unknown', so they stop counting as missing but are still reported in section 2. "
                 "Legitimate blanks (walk-in customer_id, no-promotion promo_id) are excluded.\n")
    parts.append("## 2. What each step fixed\n\n" + md_table(log[["step_no", "table", "step", "issue", "rows_before", "rows_after", "rows_affected", "action"]]) + "\n")
    if ledger is not None:
        rows = []
        for tbl, defects in ledger["tables"].items():
            for d in defects:
                hit = log[(log["table"] == tbl) & (log["ledger_key"] == d["defect"])]
                found = int(hit["rows_affected"].sum()) if len(hit) else None
                rows.append(dict(table=tbl, defect=d["defect"], injected=d["rows"], found_by_pipeline=found if found is not None else "n/a",
                                 agree="yes" if found == d["rows"] else "no"))
        cmpdf = pd.DataFrame(rows)
        parts.append("## 3. Injected defects vs defects found\n\nThe messy export was built by `src/make_messy_export.py`, which logged how many of each defect it injected. "
                     "`found_by_pipeline` is what the cleaning steps counted independently.\n\n" + md_table(cmpdf) + "\n")
    if aud is not None:
        parts.append("## 4. Audit against the clean answer key\n\nThe untouched tables in `data/raw/synthetic/` are the truth. This is possible only because the data is synthetic.\n\n" + md_table(aud) + "\n")
    parts.append("## 5. Rules and limits\n\n"
                 f"- Quantity must be {QTY_MIN} to {QTY_MAX}. Values outside are replaced with the category median quantity.\n"
                 f"- A unit price more than {PRICE_RATIO_HI:.0f} times, or less than a third of, the expected price (product-month median, scaled to the store) is replaced with that expected price.\n"
                 "- Dates are read day-first (dd/mm/YYYY), the Kenyan convention. A year that is 2024 with two digits swapped is corrected.\n"
                 "- Totals are rebuilt from the cleaned lines rather than trusted.\n"
                 "- Missing payment methods become 'Unknown' and are not guessed. Transactions with no store_id are dropped because the store cannot be recovered.\n"
                 "- Missing prices and areas are estimated, so they are approximate (see the audit).\n"
                 "- A blank customer_id means a walk-in sale and a blank promo_id means no promotion. Neither is treated as missing data.\n"
                 "- High-value baskets are flagged (`is_high_value_basket`), not removed.\n")
    Path(path).write_text("\n".join(parts), encoding="utf-8")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Clean the raw tables and build features.")
    ap.add_argument("--input", default="data/raw/pos_export", help="folder with the six raw CSVs")
    ap.add_argument("--output", default=None, help="output folder (default data/processed)")
    ap.add_argument("--report-dir", default=None, help="where to write the evidence files (default reports/)")
    ap.add_argument("--audit", action="store_true", help="compare the result with data/raw/synthetic (answer key)")
    return ap.parse_args(argv)


def main(argv=None):
    global ARGS
    ARGS = parse_args(argv)
    LOG.clear()
    in_dir = (ROOT / ARGS.input) if not Path(ARGS.input).is_absolute() else Path(ARGS.input)
    out_dir = ROOT / "data" / "processed" if not ARGS.output else Path(ARGS.output)
    rep_dir = Path(ARGS.report_dir) if ARGS.report_dir else ROOT / "reports"
    ref = load_reference()
    raw = read_tables(in_dir)
    print(f"Read raw tables from {in_dir}")

    c = {}
    c["stores"] = clean_stores(raw["stores"], ref)
    c["products"] = clean_products(raw["products"])
    c["customers"] = clean_customers(raw["customers"], ref)
    c["promotions"] = clean_promotions(raw["promotions"])
    raw_txn_ids = set(raw["transactions"]["transaction_id"])
    c["transactions"] = clean_transactions(raw["transactions"], c["stores"], c["customers"])
    c["transaction_lines"] = clean_lines(raw["transaction_lines"], c["transactions"], raw_txn_ids, c["products"], c["stores"], c["promotions"])
    c["transactions"] = reconcile_transactions(c["transactions"], c["transaction_lines"])

    feats = build_features(c, ref)

    for sub, tables in (("clean", c), ("features", feats)):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)
        for name, df in tables.items():
            df.to_csv(out_dir / sub / f"{name}.csv", index=False)
    rep_dir.mkdir(exist_ok=True)
    log = pd.DataFrame(LOG)
    sc = scorecard(raw, c)
    log.to_csv(rep_dir / "cleaning_log.csv", index=False)
    sc.to_csv(rep_dir / "cleaning_scorecard.csv", index=False)
    ledger_path = in_dir / "injection_ledger.json"
    ledger = json.load(open(ledger_path)) if ledger_path.exists() else None
    aud = None
    if ARGS.audit:
        aud = audit(c, ROOT / "data" / "raw" / "synthetic")
        aud.to_csv(rep_dir / "audit_vs_truth.csv", index=False)
    write_report(rep_dir / "cleaning_report.md", log, sc, str(in_dir.relative_to(ROOT)) if in_dir.is_relative_to(ROOT) else str(in_dir), ledger, aud)

    print(f"\n{len(log)} steps run; {int(log['rows_affected'].sum()):,} fixes applied in total.")
    print(log[log["rows_affected"] > 0][["table", "step", "rows_affected"]].to_string(index=False))
    print(f"\nClean tables    -> {out_dir / 'clean'}")
    print(f"Feature tables  -> {out_dir / 'features'}")
    print(f"Evidence        -> {rep_dir}")


if __name__ == "__main__":
    sys.exit(main())
