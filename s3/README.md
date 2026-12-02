# Object storage: keyed upsert routes

S3-compatible store 1.0.7 release binary on the box, behind a latency proxy that counts HTTP requests and bytes (`proxy.py`). Each cell: median of 3 runs on a shallow clone of one indexed base (`s3run.sh`, `upload.sh`). `table GETs` is the engine's logical count (`--stats`); `HTTP GETs`/`MiB` are counted at the proxy. Peak RSS is the CLI process. "20 ms RTT" delays every request and response by 10 ms; "125 MB/s" caps the shared downstream rate. The proxy counts a request by its method at the start of a read, so HTTP counts are approximate.

## 8,192-key mixed upsert (4,096 existing keys spread evenly + 4,096 new)

| link | rows | build | ms | peak RSS MiB | table GETs | HTTP GETs | MiB down | MiB up |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 100,000 | join (main) | 362 | 336 | 10 | 34 | 2.9 | 0.4 |
| 0 ms | 100,000 | index always | 481 | 326 | 13 | 40 | 4.6 | 0.3 |
| 0 ms | 100,000 | priced | 367 | 336 | 10 | 34 | 2.9 | 0.4 |
| 0 ms | 1,000,000 | join (main) | 698 | 484 | 15 | 44 | 27.5 | 0.5 |
| 0 ms | 1,000,000 | index always | 747 | 386 | 21 | 56 | 44.9 | 0.4 |
| 0 ms | 1,000,000 | priced | 704 | 487 | 15 | 44 | 27.5 | 0.5 |
| 0 ms | 10,000,000 | join (main) | 3454 | 1573 | 125 | 264 | 305.7 | 0.6 |
| 0 ms | 10,000,000 | index always | 3606 | 927 | 164 | 342 | 491.1 | 0.6 |
| 0 ms | 10,000,000 | priced | 3344 | 1602 | 125 | 264 | 305.7 | 0.6 |
| 20 ms RTT | 100,000 | join (main) | 1375 | 336 | 10 | 34 | 2.9 | 0.4 |
| 20 ms RTT | 100,000 | index always | 1509 | 326 | 13 | 40 | 4.6 | 0.3 |
| 20 ms RTT | 100,000 | priced | 1364 | 336 | 10 | 34 | 2.9 | 0.4 |
| 20 ms RTT | 1,000,000 | join (main) | 1717 | 480 | 15 | 44 | 27.5 | 0.5 |
| 20 ms RTT | 1,000,000 | index always | 1855 | 386 | 21 | 56 | 44.9 | 0.4 |
| 20 ms RTT | 1,000,000 | priced | 1719 | 484 | 15 | 44 | 27.5 | 0.5 |
| 20 ms RTT | 10,000,000 | join (main) | 5640 | 1597 | 125 | 264 | 305.7 | 0.6 |
| 20 ms RTT | 10,000,000 | index always | 5424 | 943 | 164 | 342 | 491.1 | 0.6 |
| 20 ms RTT | 10,000,000 | priced | 5595 | 1591 | 125 | 264 | 305.7 | 0.6 |

`index always` is the first revision of the PR (indexed whenever the tail is bounded); it was measured at 0 ms and 20 ms only. With the 125 MB/s cap and the earlier build, the indexed route took 1,987 ms vs 2,099 ms at 1M and 7,775 ms vs 8,608 ms at 10M (join vs index), which is what led to the priced route.

| link | rows | build | ms | peak RSS MiB | table GETs | HTTP GETs | MiB down | MiB up |
|---|---|---|---|---|---|---|---|---|
| 20 ms RTT, 125 MB/s | 100,000 | join (main) | 1388 | 336 | 10 | 34 | 2.9 | 0.4 |
| 20 ms RTT, 125 MB/s | 100,000 | priced | 1387 | 336 | 10 | 34 | 2.9 | 0.4 |
| 20 ms RTT, 125 MB/s | 1,000,000 | join (main) | 1913 | 485 | 15 | 44 | 27.5 | 0.5 |
| 20 ms RTT, 125 MB/s | 1,000,000 | priced | 1892 | 483 | 15 | 44 | 27.5 | 0.5 |
| 20 ms RTT, 125 MB/s | 10,000,000 | join (main) | 7670 | 1608 | 125 | 264 | 305.7 | 0.6 |
| 20 ms RTT, 125 MB/s | 10,000,000 | priced | 7539 | 1599 | 125 | 264 | 305.7 | 0.6 |

## 256-key mixed upsert (128 existing spread evenly + 128 new)

| link | rows | build | ms | peak RSS MiB | table GETs | HTTP GETs | MiB down | MiB up |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 100,000 | join (main) | 286 | 321 | 10 | 34 | 2.9 | 0.1 |
| 0 ms | 100,000 | priced | 293 | 322 | 10 | 34 | 2.9 | 0.1 |
| 0 ms | 1,000,000 | join (main) | 712 | 451 | 120 | 254 | 20.5 | 0.3 |
| 0 ms | 1,000,000 | priced | 683 | 451 | 120 | 254 | 20.5 | 0.3 |
| 0 ms | 10,000,000 | join (main) | 2164 | 1326 | 450 | 914 | 98.2 | 0.7 |
| 0 ms | 10,000,000 | priced | 1737 | 346 | 981 | 1976 | 10.3 | 1.3 |
| 20 ms RTT | 100,000 | join (main) | 1314 | 321 | 10 | 34 | 2.9 | 0.1 |
| 20 ms RTT | 100,000 | priced | 1299 | 322 | 10 | 34 | 2.9 | 0.1 |
| 20 ms RTT | 1,000,000 | join (main) | 1703 | 451 | 120 | 254 | 20.5 | 0.3 |
| 20 ms RTT | 1,000,000 | priced | 1699 | 451 | 120 | 254 | 20.5 | 0.3 |
| 20 ms RTT | 10,000,000 | join (main) | 3163 | 1322 | 450 | 914 | 98.2 | 0.7 |
| 20 ms RTT | 10,000,000 | priced | 2832 | 347 | 981 | 1976 | 10.3 | 1.3 |
| 20 ms RTT, 125 MB/s | 100,000 | join (main) | 1333 | 322 | 10 | 34 | 2.9 | 0.1 |
| 20 ms RTT, 125 MB/s | 100,000 | priced | 1325 | 321 | 10 | 34 | 2.9 | 0.1 |
| 20 ms RTT, 125 MB/s | 1,000,000 | join (main) | 1891 | 453 | 120 | 254 | 20.5 | 0.3 |
| 20 ms RTT, 125 MB/s | 1,000,000 | priced | 1767 | 452 | 120 | 254 | 20.5 | 0.3 |
| 20 ms RTT, 125 MB/s | 10,000,000 | join (main) | 3765 | 1329 | 450 | 914 | 98.2 | 0.7 |
| 20 ms RTT, 125 MB/s | 10,000,000 | priced | 2800 | 347 | 981 | 1976 | 10.3 | 1.3 |

## Unchanged by the PR

All-present (8,192 spread keys) and all-new batches take the same route on every build; their numbers are in `table-all.md`. The all-present route is always indexed (since #1248) and reads 491 MiB at 10M rows against the join's 306 MiB for the same keys.
