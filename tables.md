### Single-reader latency (µs, 100k nodes / 1.0M edges, indexed; median of 3 process p50s, range in brackets)

| query | p50 before | p50 after | p95 before | p95 after | p99 before | p99 after |
|---|---|---|---|---|---|---|
| point lookup by key | 1666 (1467–1710) | 1761 (1734–1968) | 2210 (2201–2367) | 2711 (2205–2791) | 2763 (2535–2964) | 3191 (2513–3319) |
| 1-hop (distinct count) | 4068 (3774–4340) | 4424 (4121–5581) | 4913 (4854–5577) | 6034 (5821–7879) | 5482 (5289–6190) | 7120 (6804–9049) |
| 2-hop (distinct count) | 7718 (7647–7885) | 8462 (8255–9055) | 9271 (9068–9294) | 10579 (10196–11017) | 10194 (10007–11523) | 11761 (11140–12058) |

### Reader concurrency, point lookup by key: throughput q/s and p50 / p99 latency µs (median of 3 processes)

| threads | q/s before | q/s after | speed-up | p50 before | p50 after | p99 before | p99 after |
|---|---|---|---|---|---|---|---|
| 1 | 584 | 570 | 0.98x | 1676 | 1705 | 2817 | 2960 |
| 2 | 944 | 1028 | 1.09x | 2060 | 1894 | 3115 | 2929 |
| 4 | 1476 | 1749 | 1.18x | 2617 | 2221 | 4428 | 3388 |
| 8 | 1161 | 3091 | 2.66x | 6748 | 2511 | 9865 | 3854 |
| 16 | 1160 | 3874 | 3.34x | 13265 | 3832 | 21655 | 6363 |

### Reader concurrency, 2-hop: throughput q/s and p50 / p99 latency µs (median of 3 processes)

| threads | q/s before | q/s after | speed-up | p50 before | p50 after | p99 before | p99 after |
|---|---|---|---|---|---|---|---|
| 1 | 118 | 95 | 0.81x | 8385 | 10417 | 10695 | 13993 |
| 2 | 223 | 196 | 0.88x | 8716 | 9230 | 11526 | 14339 |
| 4 | 435 | 408 | 0.94x | 8914 | 9506 | 12576 | 13412 |
| 8 | 661 | 586 | 0.89x | 11548 | 13307 | 21369 | 20634 |
| 16 | 712 | 704 | 0.99x | 20930 | 22021 | 41235 | 37738 |
