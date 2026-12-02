# Keyed merge on the indexed route: before/after

Object-storage measurements are in [s3/README.md](s3/README.md); the tables below are local disk, measured on the first revision of the change.

Release builds (`RUSTFLAGS= cargo build --release -p omnigraph-cli`), local disk
(32-core gVisor sandbox, 64 GiB), `omnigraph load --stats`, direct target.
"before" is `origin/main` at c87de9c2; "after" is the branch.
No RustFS/S3 endpoint was available, so object-store latency is **not measured**;
the table reports object-store request counts instead.

## One 8,192-row batch into a table already holding N rows

The table is built by an overwrite load, then `index build` (id BTREE covers every
fragment). `merge` = 4,096 existing ids spread across the table (retitled) + 4,096 new.
`append` = 8,192 new ids. Five repeats, each on a fresh copy of the same base.

| rows in table | op | build | median ms (min-max) | peak RSS MiB | commits | files | table GETs |
|---|---|---|---|---|---|---|---|
| 100,000 | merge | before | 174.7 (169.6-184.9) | 285.1 | 1 | 7 | 12 |
| 100,000 | merge | after | 192.3 (189.1-194.4) | 273.4 | 1 | 7 | 18 |
| 100,000 | append | before | 118.4 (108.4-127.9) | 260.3 | 1 | 6 | 2 |
| 100,000 | append | after | 112.2 (103.3-119.6) | 260.2 | 1 | 6 | 2 |
| 1,000,000 | merge | before | 440.3 (378.2-577.6) | 439.6 | 1 | 7 | 22 |
| 1,000,000 | merge | after | 325.7 (324.0-353.7) | 339.0 | 1 | 7 | 28 |
| 1,000,000 | append | before | 116.1 (112.0-125.6) | 260.4 | 1 | 6 | 6 |
| 1,000,000 | append | after | 108.0 (102.9-109.7) | 260.4 | 1 | 6 | 6 |
| 10,000,000 | merge | before | 2182.3 (2157.6-2295.0) | 1553.5 | 1 | 16 | 4243 |
| 10,000,000 | merge | after | 1573.2 (1507.3-1598.4) | 640.7 | 1 | 16 | 16561 |
| 10,000,000 | append | before | 126.1 (124.2-130.4) | 260.9 | 1 | 6 | 7 |
| 10,000,000 | append | after | 116.9 (113.4-127.6) | 261.1 | 1 | 6 | 7 |

`table GETs` is the logical object-store GET count on the table plane from `--stats`.

## Ingest of N fresh rows in 8,192-row chunks (the keyed cap), empty table

| rows | op | build | chunks | total s | commits | files | max per-chunk peak RSS MiB |
|---|---|---|---|---|---|---|---|
| 100,000 | append | before | 13 | 2.8 | 14 | 90 | 266 |
| 100,000 | append | after | 13 | 2.7 | 14 | 90 | 267 |
| 100,000 | merge | before | 13 | 3.0 | 14 | 90 | 279 |
| 100,000 | merge | after | 13 | 3.0 | 14 | 90 | 281 |
| 1,000,000 | append | before | 123 | 38.5 | 124 | 750 | 282 |
| 1,000,000 | append | after | 123 | 32.1 | 124 | 750 | 281 |
| 1,000,000 | merge | before | 123 | 45.0 | 124 | 750 | 384 |
| 1,000,000 | merge | after | 123 | 43.4 | 124 | 750 | 383 |

The ingest path into a table with no id index never reaches the indexed route, so
before and after are the same code path there. Ingest at 10M rows (1,221 chunks and
commits at the 8,192-row cap) was not run; the 10M row above measures one batch into
a 10M-row table.

Files: `run.sh`, `ingest.sh`, `gen.py`, `gen2.py`, `schema.pg` reproduce the runs;
`raw/` holds every `--stats` file.
