# Data provenance

## Source

Credit Card Transactions Fraud Detection Dataset (Sparkov simulated
transactions), by Kartik Shenoy (`kartik2112/fraud-detection` on
Kaggle), generated with Brandon Harris's Sparkov Data Generation tool.
**License: CC0 1.0** (public domain dedication, per the Kaggle data
card). Synthetic data: no real cardholders, cards, or merchants.

Kaggle requires an account for download, so the files were acquired
2026-12-23 from the public Hugging Face mirror `SlimG/transactions`
and verified by SHA-256 against the canonical Kaggle file hashes.
Raw files live in `data/raw/` and are gitignored — never committed.

## Verified files (2026-12-23, checksum OK)

| File | Bytes | SHA-256 |
|---|---|---|
| `fraudTrain.csv` | 335 MB | `fd7139200dbfcbed0b6742bbe05a4f1abce532c4fef20918228a651647a3e75d` |
| `fraudTest.csv` | 144 MB | `12d553ab19440c752d2531ee1af44bb64f12cc3d3839f1649f19e81c230545f0` |

## Measured facts (2026-12-23, pre-ingestion scan)

| | fraudTrain | fraudTest |
|---|---|---|
| Rows | 1,296,675 | 555,719 |
| Fraud | 7,506 (0.5789%) | 2,145 (0.3860%) |
| Period | 2019-01-01 00:00:18 → 2020-06-21 12:13:37 | 2020-06-21 12:14:25 → 2020-12-31 23:59:34 |
| Distinct cards | 983 | 924 |
| Distinct merchants | 693 | 693 |
| Categories | 14 | 14 |
| Duplicate `trans_num` | 0 | 0 |
| Nulls (checked columns) | 0 | 0 |

Total: 1,852,394 rows, 9,651 fraud (0.521%). Columns (23 incl. index):
`trans_date_trans_time, cc_num, merchant, category, amt, first, last,
gender, street, city, state, zip, lat, long, city_pop, job, dob,
trans_num, unix_time, merch_lat, merch_long, is_fraud`.

## Rejected mirror (do not use)

`dazzle-nu/CIS435-CreditCardFraudDetection` on Hugging Face was tried
first and rejected: Excel-truncated at 1,048,575 rows, dates
reformatted, `cc_num` in scientific notation with precision destroyed.
Any re-download must pass the SHA-256 checks above before use.

## Reproduce

`scripts/download_data.py` (OpenSpec Change 1) downloads from the
mirror (or Kaggle CLI if configured) and verifies checksums.
