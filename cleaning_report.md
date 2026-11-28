# Cleaning report

Input: `data/raw/pos_export`. Every figure below is produced by `src/clean_data.py` on this run.

## 1. Before and after, by table

Counts of problems in the raw tables and in the cleaned tables.

**stores**

| metric | before | after |
|---|---|---|
| Rows | 30 | 30 |
| Exact duplicate rows | 0 | 0 |
| Missing values (excluding legitimate blanks) | 0 | 0 |
| Numeric cells stored as text | 1 | 0 |
| Date cells not in YYYY-MM-DD | 4 | 0 |
| Distinct spellings in county | 14 | 12 |
| Distinct spellings in format | 3 | 3 |
| Distinct spellings in catchment_type | 3 | 3 |

**products**

| metric | before | after |
|---|---|---|
| Rows | 408 | 400 |
| Exact duplicate rows | 8 | 0 |
| Missing values (excluding legitimate blanks) | 5 | 0 |
| Numeric cells stored as text | 0 | 0 |
| Date cells not in YYYY-MM-DD | 0 | 0 |
| Distinct spellings in category | 40 | 10 |
| Distinct spellings in unit_size | 40 | 26 |

**customers**

| metric | before | after |
|---|---|---|
| Rows | 8,040 | 8,000 |
| Exact duplicate rows | 40 | 0 |
| Missing values (excluding legitimate blanks) | 0 | 15 |
| Numeric cells stored as text | 700 | 0 |
| Date cells not in YYYY-MM-DD | 1,200 | 0 |
| Distinct spellings in gender | 12 | 3 |
| Distinct spellings in age_band | 9 | 5 |
| Distinct spellings in home_county | 48 | 12 |

**promotions**

| metric | before | after |
|---|---|---|
| Rows | 23 | 23 |
| Exact duplicate rows | 0 | 0 |
| Missing values (excluding legitimate blanks) | 0 | 0 |
| Numeric cells stored as text | 4 | 0 |
| Date cells not in YYYY-MM-DD | 0 | 0 |

**transactions**

| metric | before | after |
|---|---|---|
| Rows | 60,300 | 59,990 |
| Exact duplicate rows | 300 | 0 |
| Missing values (excluding legitimate blanks) | 460 | 120 |
| Numeric cells stored as text | 18,000 | 0 |
| Date cells not in YYYY-MM-DD | 12,000 | 0 |
| Distinct spellings in payment_method | 19 | 5 |
| Net amount negative | 25 | 0 |
| ISO dates outside 2024 (year typos) | 20 | 0 |
| Orphan lines (no matching transaction) | 40 | 0 |

**transaction_lines**

| metric | before | after |
|---|---|---|
| Rows | 191,088 | 190,415 |
| Exact duplicate rows | 600 | 0 |
| Missing values (excluding legitimate blanks) | 220 | 0 |
| Numeric cells stored as text | 800 | 0 |
| Date cells not in YYYY-MM-DD | 0 | 0 |
| Quantity outside 1-50 | 75 | 0 |
| Rows whose line_net disagrees with quantity x price - discount | 263 | 0 |

How to read this: text and date counts are cells, not rows (a transaction with three text amounts counts 3). Missing values can go up when an impossible value is replaced by a blank (for example future registration dates), and blank payment methods become the label 'Unknown', so they stop counting as missing but are still reported in section 2. Legitimate blanks (walk-in customer_id, no-promotion promo_id) are excluded.

## 2. What each step fixed

| step_no | table | step | issue | rows_before | rows_after | rows_affected | action |
|---|---|---|---|---|---|---|---|
| 1 | stores | Remove exact duplicates | Whole row repeated | 30 | 30 | 0 | Dropped repeats |
| 2 | stores | Standardise county names | Name differs from the reference name for its county code | 30 | 30 | 3 | Name set from KNBS county code |
| 3 | stores | Parse opening_date | Dates not in YYYY-MM-DD | 30 | 30 | 4 | Parsed day-first formats to dates |
| 4 | stores | Parse floor_area_sqm | Numbers written with a thousands comma | 30 | 30 | 1 | Stripped commas, converted to number |
| 5 | stores | Fix impossible floor area | Area of 0 or blank | 30 | 30 | 1 | Replaced with the median area of stores of the same format |
| 6 | products | Remove exact duplicates | Whole row repeated | 408 | 400 | 8 | Dropped repeats |
| 7 | products | Remove repeated product_id | Same key, different values | 400 | 400 | 0 | Kept first |
| 8 | products | Standardise category labels | Case, spacing or '&'/'and' differences | 400 | 400 | 60 | Mapped to the most frequent spelling |
| 9 | products | Standardise unit_size | Upper/lower case differences | 400 | 400 | 28 | Mapped to the most frequent spelling |
| 10 | products | Impute missing base price | Blank price | 400 | 400 | 5 | Median price of the same item and size across brands (approximate) |
| 11 | customers | Remove exact duplicates | Whole row repeated | 8,040 | 8,000 | 40 | Dropped repeats |
| 12 | customers | Remove repeated customer_id | Same key, different values | 8,000 | 8,000 | 0 | Kept first |
| 13 | customers | Standardise gender | female/Male/f/m and spacing variants | 8,000 | 8,000 | 900 | Mapped to F, M or Unspecified |
| 14 | customers | Convert loyalty flag to 0/1 | Yes/No/Y/N/True/False text | 8,000 | 8,000 | 700 | Mapped to integer 0/1 |
| 15 | customers | Standardise age_band | En dash instead of hyphen | 8,000 | 8,000 | 270 | Mapped to the most frequent spelling |
| 16 | customers | Standardise home_county | Case or trailing-space variants | 8,000 | 8,000 | 400 | Name set from KNBS county code |
| 17 | customers | Parse registration_date | Dates not in YYYY-MM-DD | 8,000 | 8,000 | 1,200 | Parsed day-first format to dates |
| 18 | customers | Invalidate future registration dates | Registration after 31 Dec 2024 | 8,000 | 8,000 | 15 | Set to missing (true date unknown) |
| 19 | promotions | Parse discount_pct | Percent signs in numbers | 23 | 23 | 4 | Stripped %, converted to number |
| 20 | promotions | Fix reversed dates | Start date after end date | 23 | 23 | 1 | Swapped start and end |
| 21 | transactions | Remove exact duplicates | Whole row repeated (batch re-send) | 60,300 | 60,000 | 300 | Dropped repeats |
| 22 | transactions | Remove repeated transaction_id | Same key, different values | 60,000 | 60,000 | 0 | Kept first |
| 23 | transactions | Parse transaction_date (dd/mm/YYYY) | Dates written day/month/year | 60,000 | 60,000 | 9,000 | Parsed with day-first format |
| 24 | transactions | Parse transaction_date (dd-Mon-YYYY) | Dates written like 05-Mar-2024 | 60,000 | 60,000 | 3,000 | Parsed with month-name format |
| 25 | transactions | Fix year typos | Year not 2024 but 2024 with two digits swapped | 60,000 | 60,000 | 20 | Year corrected |
| 26 | transactions | Drop undatable rows | Date missing, unparseable or outside 2024 after fixes | 60,000 | 60,000 | 0 | Dropped |
| 27 | transactions | Flag missing transaction_time | Time blank | 60,000 | 60,000 | 120 | Left missing; daypart set to 'Unknown' |
| 28 | transactions | Parse money columns | Amounts written like 'KES 1,234.50' | 60,000 | 60,000 | 6,000 | Stripped text, converted to number |
| 29 | transactions | Standardise payment_method | Spelling and case variants | 60,000 | 60,000 | 7,200 | Mapped to Cash, M-Pesa, Airtel Money, Card |
| 30 | transactions | Flag missing payment_method | Payment method blank | 60,000 | 60,000 | 180 | Set to 'Unknown' (not guessed) |
| 31 | transactions | Drop rows with no store | store_id blank, cannot be repaired | 60,000 | 59,990 | 10 | Dropped (their lines become orphans) |
| 32 | transactions | Check store foreign key | store_id not in stores | 59,990 | 59,990 | 0 | Dropped |
| 33 | transactions | Check customer foreign key | customer_id not in customers (blank = walk-in, kept) | 59,990 | 59,990 | 0 | Set to blank |
| 34 | transaction_lines | Remove exact duplicates | Whole row repeated | 191,088 | 190,488 | 600 | Dropped repeats |
| 35 | transaction_lines | Remove repeated line_id | Same key, different values | 190,488 | 190,488 | 0 | Kept first |
| 36 | transaction_lines | Drop orphan lines (id never existed) | transaction_id not in the transactions file | 190,488 | 190,448 | 40 | Dropped |
| 37 | transaction_lines | Drop orphan lines (parent transaction removed) | Parent transaction was dropped as unrepairable | 190,448 | 190,415 | 33 | Dropped |
| 38 | transaction_lines | Check product foreign key | product_id not in products | 190,415 | 190,415 | 0 | Dropped |
| 39 | transaction_lines | Parse discount_pct | Percent signs in numbers | 190,415 | 190,415 | 800 | Stripped %, converted to number |
| 40 | transaction_lines | Standardise promo_id | Lower-case ids | 190,415 | 190,415 | 300 | Upper-cased |
| 41 | transaction_lines | Check promotion foreign key | promo_id not in promotions (blank = no promotion, kept) | 190,415 | 190,415 | 0 | Set to blank |
| 42 | transaction_lines | Fix quantity above the limit | Quantity above 50 | 190,415 | 190,415 | 45 | Replaced with the median quantity of the category |
| 43 | transaction_lines | Fix quantity of zero or below | Quantity 0 or negative (no returns table exists) | 190,415 | 190,415 | 30 | Replaced with the median quantity of the category |
| 44 | transaction_lines | Impute missing unit_price | Price blank | 190,415 | 190,415 | 220 | Median price of that product in that month, scaled to the store (approximate) |
| 45 | transaction_lines | Correct price outliers | Price more than 3x (or under 1/3) the expected price | 190,415 | 190,415 | 40 | Replaced with the expected price |
| 46 | transaction_lines | Recompute line totals | Stored line_net disagrees with quantity x price - discount | 190,415 | 190,415 | 150 | Recomputed from quantity, price and discount % (rows with a corrected price or quantity are recomputed too) |
| 47 | transactions | Fill missing net_kes from lines | net_kes blank | 59,990 | 59,990 | 150 | Derived as the sum of line totals |
| 48 | transactions | Fix negative net_kes | Amount stored with a minus sign | 59,990 | 59,990 | 25 | Derived as the sum of line totals |
| 49 | transactions | Reconcile totals with lines | Stored net differs from the sum of its lines (mostly after line corrections) | 59,990 | 59,990 | 67 | Totals and n_lines rebuilt from the cleaned lines |
| 50 | transactions | Check every transaction has lines | Transactions with no surviving lines (kept with stored totals) | 59,990 | 59,990 | 0 | Flagged only |

## 3. Injected defects vs defects found

The messy export was built by `src/make_messy_export.py`, which logged how many of each defect it injected. `found_by_pipeline` is what the cleaning steps counted independently.

| table | defect | injected | found_by_pipeline | agree |
|---|---|---|---|---|
| stores | county_name_variant | 3 | 3 | yes |
| stores | date_format_dd/mm/YYYY | 4 | 4 | yes |
| stores | number_as_text | 1 | 1 | yes |
| stores | invalid_zero_area | 1 | 1 | yes |
| products | category_label_variant | 60 | 60 | yes |
| products | unit_size_case_variant | 28 | 28 | yes |
| products | missing_base_price | 5 | 5 | yes |
| products | exact_duplicate_rows | 8 | 8 | yes |
| customers | gender_label_variant | 900 | 900 | yes |
| customers | loyalty_flag_as_text | 700 | 700 | yes |
| customers | date_format_dd/mm/YYYY | 1,200 | 1,200 | yes |
| customers | future_registration_date | 15 | 15 | yes |
| customers | county_name_variant | 400 | 400 | yes |
| customers | age_band_en_dash | 270 | 270 | yes |
| customers | exact_duplicate_rows | 40 | 40 | yes |
| promotions | percent_as_text | 4 | 4 | yes |
| promotions | start_after_end | 1 | 1 | yes |
| transactions | date_format_dd/mm/YYYY | 9,000 | 9,000 | yes |
| transactions | date_format_dd-Mon-YYYY | 3,000 | 3,000 | yes |
| transactions | year_typo_2042 | 20 | 20 | yes |
| transactions | amount_as_text | 6,000 | 6,000 | yes |
| transactions | payment_label_variant | 7,200 | 7,200 | yes |
| transactions | missing_payment_method | 180 | 180 | yes |
| transactions | missing_time | 120 | 120 | yes |
| transactions | missing_net | 150 | 150 | yes |
| transactions | negative_net | 25 | 25 | yes |
| transactions | missing_store_id | 10 | 10 | yes |
| transactions | exact_duplicate_rows | 300 | 300 | yes |
| transaction_lines | missing_unit_price | 220 | 220 | yes |
| transaction_lines | quantity_outlier_high | 45 | 45 | yes |
| transaction_lines | quantity_zero_or_negative | 30 | 30 | yes |
| transaction_lines | price_outlier_x100 | 40 | 40 | yes |
| transaction_lines | percent_as_text | 800 | 800 | yes |
| transaction_lines | stale_line_total | 150 | 150 | yes |
| transaction_lines | promo_id_lower_case | 300 | 300 | yes |
| transaction_lines | exact_duplicate_rows | 600 | 600 | yes |
| transaction_lines | orphan_lines | 40 | 40 | yes |

## 4. Audit against the clean answer key

The untouched tables in `data/raw/synthetic/` are the truth. This is possible only because the data is synthetic.

| table | metric | rows_compared | rows_matching | match_pct | note |
|---|---|---|---|---|---|
| transactions | transaction_date equals the truth | 59,990 | 59,990 | 100.0 |  |
| transactions | net_kes within 0.05 KES of the truth | 59,990 | 59,922 | 99.89 |  |
| transactions | payment_method equals the truth (excluding 'Unknown') | 59,810 | 59,810 | 100.0 |  |
| transaction_lines | quantity equals the truth | 190,415 | 190,361 | 99.97 |  |
| transaction_lines | unit_price within 1 KES of the truth | 190,415 | 190,415 | 100.0 |  |
| transaction_lines | line_net within 1 KES of the truth | 190,415 | 190,350 | 99.97 |  |
| customers | gender equals the truth | 8,000 | 8,000 | 100.0 |  |
| customers | age_band equals the truth | 8,000 | 8,000 | 100.0 |  |
| customers | home_county equals the truth | 8,000 | 8,000 | 100.0 |  |
| customers | loyalty_member equals the truth | 8,000 | 8,000 | 100.0 |  |
| products | category equals the truth | 400 | 400 | 100.0 |  |
| products | base_price within 5 KES of the truth (incl. imputed) | 400 | 396 | 99.0 |  |
| stores | floor_area within 600 sqm of the truth (incl. imputed) | 30 | 29 | 96.67 |  |
| transactions | Coverage: truth transactions kept in the clean table | 60,000 | 59,990 | 99.983 | Unrepairable: store_id blank |
| transaction_lines | Coverage: truth lines kept in the clean table | 190,448 | 190,415 | 99.983 | Lines of the unrepairable transactions |

## 5. Rules and limits

- Quantity must be 1 to 50. Values outside are replaced with the category median quantity.
- A unit price more than 3 times, or less than a third of, the expected price (product-month median, scaled to the store) is replaced with that expected price.
- Dates are read day-first (dd/mm/YYYY), the Kenyan convention. A year that is 2024 with two digits swapped is corrected.
- Totals are rebuilt from the cleaned lines rather than trusted.
- Missing payment methods become 'Unknown' and are not guessed. Transactions with no store_id are dropped because the store cannot be recovered.
- Missing prices and areas are estimated, so they are approximate (see the audit).
- A blank customer_id means a walk-in sale and a blank promo_id means no promotion. Neither is treated as missing data.
- High-value baskets are flagged (`is_high_value_basket`), not removed.
