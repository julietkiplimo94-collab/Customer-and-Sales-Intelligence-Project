#!/usr/bin/env python3
"""
make_messy_export.py - simulate a MESSY point-of-sale export from the clean synthetic tables.

Why this exists
---------------
The tables in data/raw/synthetic/ come straight from a generator, so they have no real-world
defects. A cleaning pipeline run on them would fix nothing and prove nothing. This script copies
the same tables into data/raw/pos_export/ and injects a documented set of defects of the kind a
real POS or CRM export has: duplicated rows, amounts stored as text, mixed date formats,
inconsistent labels, missing values and outliers.

These defects are INJECTED by this script. They are not defects found in real data. The exact
count of each one is written to data/raw/pos_export/injection_ledger.json, and the clean tables
in data/raw/synthetic/ act as an answer key so the cleaning pipeline can be audited.

Usage:  python src/make_messy_export.py [--seed 42]
Needs:  pandas and numpy (see requirements.txt)
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "raw" / "synthetic"
OUT = ROOT / "data" / "raw" / "pos_export"


class Pool:
    """Hands out disjoint row positions so one row never receives two defects."""

    def __init__(self, n, rng):
        self.order = rng.permutation(n)
        self.ptr = 0

    def take(self, k):
        idx = self.order[self.ptr:self.ptr + k]
        self.ptr += k
        return idx

    def rest(self):
        return self.order[self.ptr:]


def add_duplicates(df, positions):
    """Insert an exact copy of each chosen row directly after the original."""
    dup = df.iloc[positions].copy()
    dup.index = dup.index.astype(float) + 0.5
    out = pd.concat([df.astype({}), dup]).sort_index(kind="stable")
    return out.reset_index(drop=True)


def main():
    rng = np.random.default_rng(ARGS.seed)
    OUT.mkdir(parents=True, exist_ok=True)
    ledger = {"seed": ARGS.seed, "note": "Defects below were INJECTED by make_messy_export.py.", "tables": {}}

    def rec(table, name, count, description):
        ledger["tables"].setdefault(table, []).append(
            {"defect": name, "rows": int(count), "description": description})

    t = {n: pd.read_csv(CLEAN / f"{n}.csv", dtype=str) for n in
         ["stores", "products", "customers", "promotions", "transactions", "transaction_lines"]}

    # ---------------------------------------------------------------- stores
    s = t["stores"]
    p = Pool(len(s), rng)
    i = p.take(3); s.loc[s.index[i], "county"] = s.loc[s.index[i], "county"].str.upper()
    rec("stores", "county_name_variant", len(i), "County name in upper case")
    i = p.take(4)
    s.loc[s.index[i], "opening_date"] = pd.to_datetime(s.loc[s.index[i], "opening_date"]).dt.strftime("%d/%m/%Y")
    rec("stores", "date_format_dd/mm/YYYY", len(i), "opening_date written as dd/mm/YYYY")
    i = p.take(1); s.loc[s.index[i], "floor_area_sqm"] = "3,200"
    rec("stores", "number_as_text", len(i), "floor_area_sqm written with a thousands comma")
    i = p.take(1); s.loc[s.index[i], "floor_area_sqm"] = "0"
    rec("stores", "invalid_zero_area", len(i), "floor_area_sqm of 0 (impossible)")
    t["stores"] = s

    # -------------------------------------------------------------- products
    pr = t["products"]
    p = Pool(len(pr), rng)
    i = p.take(60)
    before = pr["category"].copy()
    for k, pos in enumerate(i):
        v = pr.at[pr.index[pos], "category"]
        opts = [v.lower(), v + " ", v.replace("&", "and"), "  " + v]
        pr.at[pr.index[pos], "category"] = next(o for o in opts[k % 4:] + opts[:k % 4] if o != v)
    rec("products", "category_label_variant", (before != pr["category"]).sum(), "Category in lower case, with spaces or 'and' for '&'")
    i = p.take(30)
    before = pr["unit_size"].copy()
    pr.loc[pr.index[i], "unit_size"] = pr.loc[pr.index[i], "unit_size"].str.upper()
    rec("products", "unit_size_case_variant", (before != pr["unit_size"]).sum(), "unit_size in upper case (only counted where it changes the text)")
    i = p.take(5); pr.loc[pr.index[i], "base_price_kes"] = np.nan
    rec("products", "missing_base_price", len(i), "base_price_kes blank")
    dups = rng.choice(p.rest(), 8, replace=False)
    t["products"] = add_duplicates(pr, dups)
    rec("products", "exact_duplicate_rows", len(dups), "Whole product row repeated")

    # ------------------------------------------------------------- customers
    c = t["customers"]
    p = Pool(len(c), rng)
    i = p.take(900)
    variants = {"F": ["female", "Female", "f", " F"], "M": ["male", "MALE", "m", "Male"], "Unspecified": ["unspecified"]}
    for pos in i:
        g = c.at[c.index[pos], "gender"]
        c.at[c.index[pos], "gender"] = rng.choice(variants[g])
    rec("customers", "gender_label_variant", len(i), "Gender written as female/Male/f/m etc.")
    i = p.take(700)
    for pos in i:
        v = c.at[c.index[pos], "loyalty_member"]
        c.at[c.index[pos], "loyalty_member"] = rng.choice(["Yes", "Y", "True"] if v == "1" else ["No", "N", "False"])
    rec("customers", "loyalty_flag_as_text", len(i), "loyalty_member written as Yes/No/Y/N/True/False")
    i = p.take(1200)
    c.loc[c.index[i], "registration_date"] = pd.to_datetime(c.loc[c.index[i], "registration_date"]).dt.strftime("%d/%m/%Y")
    rec("customers", "date_format_dd/mm/YYYY", len(i), "registration_date written as dd/mm/YYYY")
    i = p.take(15)
    c.loc[c.index[i], "registration_date"] = [f"2027-{rng.integers(1, 13):02d}-{rng.integers(1, 28):02d}" for _ in i]
    rec("customers", "future_registration_date", len(i), "registration_date in 2027 (impossible)")
    i = p.take(400)
    before = c["home_county"].copy()
    for k, pos in enumerate(i):
        v = c.at[c.index[pos], "home_county"]
        opts = [v.lower(), v.upper(), v + " "]
        c.at[c.index[pos], "home_county"] = next(o for o in opts[k % 3:] + opts[:k % 3] if o != v)
    rec("customers", "county_name_variant", (before != c["home_county"]).sum(), "home_county in lower/upper case or with trailing space")
    i = p.take(300)
    before = c["age_band"].copy()
    c.loc[c.index[i], "age_band"] = c.loc[c.index[i], "age_band"].str.replace("-", "\u2013", regex=False)
    rec("customers", "age_band_en_dash", (before != c["age_band"]).sum(), "age_band written with an en dash (only bands that contain a hyphen change)")
    dups = rng.choice(p.rest(), 40, replace=False)
    t["customers"] = add_duplicates(c, dups)
    rec("customers", "exact_duplicate_rows", len(dups), "Whole customer row repeated")

    # ------------------------------------------------------------ promotions
    pm = t["promotions"]
    p = Pool(len(pm), rng)
    i = p.take(4); pm.loc[pm.index[i], "discount_pct"] = pm.loc[pm.index[i], "discount_pct"].astype(float).astype(int).astype(str) + "%"
    rec("promotions", "percent_as_text", len(i), "discount_pct written like '10%'")
    i = p.take(1)
    a, b = pm.loc[pm.index[i], "start_date"].values[0], pm.loc[pm.index[i], "end_date"].values[0]
    pm.loc[pm.index[i], "start_date"], pm.loc[pm.index[i], "end_date"] = b, a
    rec("promotions", "start_after_end", len(i), "start_date and end_date swapped")
    t["promotions"] = pm

    # ---------------------------------------------------------- transactions
    tx = t["transactions"]
    n = len(tx)
    p = Pool(n, rng)
    d = pd.to_datetime(tx["transaction_date"])
    i = p.take(9000); tx.loc[tx.index[i], "transaction_date"] = d.iloc[i].dt.strftime("%d/%m/%Y").values
    rec("transactions", "date_format_dd/mm/YYYY", len(i), "transaction_date written as dd/mm/YYYY")
    i = p.take(3000); tx.loc[tx.index[i], "transaction_date"] = d.iloc[i].dt.strftime("%d-%b-%Y").values
    rec("transactions", "date_format_dd-Mon-YYYY", len(i), "transaction_date written like 05-Mar-2024")
    i = p.take(20); tx.loc[tx.index[i], "transaction_date"] = d.iloc[i].dt.strftime("2042-%m-%d").values
    rec("transactions", "year_typo_2042", len(i), "Year typed as 2042 instead of 2024 (digits swapped)")
    i = p.take(6000)
    for col in ["gross_kes", "discount_kes", "net_kes"]:
        tx.loc[tx.index[i], col] = tx.loc[tx.index[i], col].astype(float).map(lambda x: f"KES {x:,.2f}")
    rec("transactions", "amount_as_text", len(i), "gross/discount/net written like 'KES 1,234.50'")
    canon = {"Cash": ["cash", "CASH", " Cash"], "M-Pesa": ["mpesa", "M-PESA", "Mpesa ", "m-pesa", "MPESA"],
             "Airtel Money": ["airtel money", "Airtel  Money", "AIRTEL MONEY", "airtelmoney"],
             "Card": ["card ", "CARD", "card"]}
    i = p.take(7200)
    for pos in i:
        tx.at[tx.index[pos], "payment_method"] = rng.choice(canon[tx.at[tx.index[pos], "payment_method"]])
    rec("transactions", "payment_label_variant", len(i), "payment_method spelled/cased inconsistently")
    i = p.take(180); tx.loc[tx.index[i], "payment_method"] = np.nan
    rec("transactions", "missing_payment_method", len(i), "payment_method blank")
    i = p.take(120); tx.loc[tx.index[i], "transaction_time"] = np.nan
    rec("transactions", "missing_time", len(i), "transaction_time blank")
    i = p.take(150); tx.loc[tx.index[i], "net_kes"] = np.nan
    rec("transactions", "missing_net", len(i), "net_kes blank (recoverable from lines)")
    i = p.take(25); tx.loc[tx.index[i], "net_kes"] = "-" + tx.loc[tx.index[i], "net_kes"].astype(str)
    rec("transactions", "negative_net", len(i), "net_kes stored with a minus sign (recoverable from lines)")
    i = p.take(10); tx.loc[tx.index[i], "store_id"] = np.nan
    rec("transactions", "missing_store_id", len(i), "store_id blank (not recoverable)")
    dups = rng.choice(p.rest(), 300, replace=False)
    t["transactions"] = add_duplicates(tx, dups)
    rec("transactions", "exact_duplicate_rows", len(dups), "Whole transaction row repeated (batch re-send)")

    # ----------------------------------------------------------------- lines
    ln = t["transaction_lines"]
    n = len(ln)
    p = Pool(n, rng)
    i = p.take(220); ln.loc[ln.index[i], "unit_price_kes"] = np.nan
    rec("transaction_lines", "missing_unit_price", len(i), "unit_price_kes blank")
    i = p.take(45); ln.loc[ln.index[i], "quantity"] = rng.integers(100, 1000, len(i)).astype(str)
    rec("transaction_lines", "quantity_outlier_high", len(i), "quantity of 100 to 999 (keying error)")
    i = p.take(30); ln.loc[ln.index[i], "quantity"] = rng.choice(["0", "-1"], len(i))
    rec("transaction_lines", "quantity_zero_or_negative", len(i), "quantity of 0 or -1")
    i = p.take(40); ln.loc[ln.index[i], "unit_price_kes"] = (ln.loc[ln.index[i], "unit_price_kes"].astype(float) * 100).astype(str)
    rec("transaction_lines", "price_outlier_x100", len(i), "unit_price multiplied by 100 (decimal slip)")
    i = p.take(800); ln.loc[ln.index[i], "discount_pct"] = ln.loc[ln.index[i], "discount_pct"].astype(float).map(lambda x: f"{x}%")
    rec("transaction_lines", "percent_as_text", len(i), "discount_pct written like '10.0%'")
    i = p.take(150)
    ln.loc[ln.index[i], "line_net_kes"] = (ln.loc[ln.index[i], "line_net_kes"].astype(float) * rng.uniform(0.8, 1.2, len(i))).round(2).astype(str)
    rec("transaction_lines", "stale_line_total", len(i), "line_net_kes does not equal quantity x price - discount")
    used = set(p.order[:p.ptr])
    promo_pos = np.array([k for k in np.where(ln["promo_id"].notna())[0] if k not in used])
    i = rng.choice(promo_pos, 300, replace=False)
    ln.loc[ln.index[i], "promo_id"] = ln.loc[ln.index[i], "promo_id"].str.lower()
    rec("transaction_lines", "promo_id_lower_case", len(i), "promo_id written in lower case")
    used |= set(i)
    free = np.array([k for k in p.rest() if k not in set(i)])
    dups = rng.choice(free, 600, replace=False)
    out = add_duplicates(ln, dups)
    rec("transaction_lines", "exact_duplicate_rows", len(dups), "Whole line row repeated")
    orphan = ln.iloc[rng.choice(n, 40, replace=False)].copy()
    orphan["line_id"] = [str(900000 + k) for k in range(40)]
    orphan["transaction_id"] = [f"T99990{k:02d}" for k in range(40)]
    t["transaction_lines"] = pd.concat([out, orphan], ignore_index=True)
    rec("transaction_lines", "orphan_lines", 40, "Lines pointing at transaction ids that do not exist")

    # ----------------------------------------------------------------- write
    ledger["files"] = {}
    for name, df in t.items():
        df.to_csv(OUT / f"{name}.csv", index=False)
        ledger["files"][f"{name}.csv"] = {"rows": len(df)}
    with open(OUT / "injection_ledger.json", "w") as f:
        json.dump(ledger, f, indent=2)
    total = sum(d["rows"] for v in ledger["tables"].values() for d in v)
    print(f"Wrote messy export to {OUT}  ({total:,} defect instances injected; see injection_ledger.json)")
    for name, v in ledger["files"].items():
        print(f"  {name:28s} {v['rows']:>9,} rows")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ARGS = ap.parse_args()
    main()
