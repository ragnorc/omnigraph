# PR 1: before and after, captured output summarised

Before = release binaries of `0cc957b6` with that tree's scripts (old env names). After = release binaries of this branch with this branch's scripts. Host: 32 visible CPUs, 64 GB, gVisor sandbox, Linux 4.19. Two repetitions, interleaved (before r1, after r1, before r2, after r2). Raw output: `before.rep{1,2}.txt`, `after.rep{1,2}.txt`, `rerunA.txt`, `rerunB.txt`; driver: `drive.sh`.

## scripts/measure-cpu-budget.py (1.5M unindexed rows, closed-loop full scans, 10 s; refused = HTTP 429)

| configuration | before r1 / r2 | after r1 / r2 |
|---|---|---|
| unset, 12 clients | ok 18394, refused 0, 5.81 cores, 49 thr / ok 18839, refused 0, 5.70 cores, 50 thr | ok 15281, refused 0, 5.78 cores, 49 thr / ok 17380, refused 0, 5.71 cores, 49 thr |
| cores 4 only | ok 19988, refused 0, 4.61 cores, 16 thr / ok 17720, refused 0, 4.62 cores, 16 thr | ok 16387, refused 0, 4.57 cores, 18 thr / ok 18133, refused 0, 4.63 cores, 18 thr |
| claim 4 only | ok 15183, refused 1442, 3.20 cores, 43 thr / ok 14413, refused 1460, 3.02 cores, 43 thr | ok 13997, refused 1452, 3.17 cores, 43 thr / ok 14289, refused 1448, 3.17 cores, 43 thr |
| cores 4 + claim 4 | ok 15578, refused 1467, 2.96 cores, 12 thr / ok 14113, refused 1473, 2.91 cores, 13 thr | ok 13249, refused 1412, 3.46 cores, 12 thr / ok 13723, refused 1455, 2.97 cores, 12 thr |
| claim 4, 4 clients | ok 13101, refused 0, 2.87 cores, 43 thr / ok 14719, refused 0, 2.86 cores, 43 thr | ok 13411, refused 0, 2.78 cores, 42 thr / ok 13773, refused 0, 2.93 cores, 42 thr |

## scripts/measure-compute-classes.py (600k rows x 64-d, readers by key, an optimize and an export in the background)

A unlimited, 8 clients. B claim 8, 8 clients. D claim 4, 8 clients. F claim 8, 32 clients. G claim 8 and cores 4, 8 clients. (claim = `OMNIGRAPH_COMPUTE_INFLIGHT_MAX` before, `OMNIGRAPH_CPU_CLAIM_CORES` after.)

| scenario, window | before r1 / r2 | after r1 / r2 |
|---|---|---|
| A alone | ok 5392, ref 0, p99 16.1 ms, 10.7 c / ok 6292, ref 0, p99 14.1 ms, 10.9 c | ok 5690, ref 0, p99 15.5 ms, 10.8 c / ok 5329, ref 0, p99 17.1 ms, 10.7 c |
| A while optimize builds indexes | ok 540, ref 0, p99 51.7 ms, 15.9 c / ok 668, ref 0, p99 44.1 ms, 15.4 c | ok 691, ref 0, p99 66.4 ms, 15.0 c / ok 643, ref 0, p99 65.0 ms, 14.9 c |
| A while one export streams | ok 3601, ref 0, p99 11.0 ms, 7.6 c / ok 3615, ref 0, p99 9.9 ms, 7.6 c | ok 3329, ref 0, p99 12.2 ms, 7.7 c / ok 3526, ref 0, p99 12.4 ms, 7.8 c |
| B alone | ok 5558, ref 0, p99 16.0 ms, 11.1 c / ok 6361, ref 0, p99 15.0 ms, 10.8 c | ok 5576, ref 0, p99 16.2 ms, 10.5 c / ok 3105, ref 0, p99 19.7 ms, 6.8 c |
| B while optimize builds indexes | ok 414, ref 72, p99 42.6 ms, 9.2 c / ok 578, ref 72, p99 45.1 ms, 11.4 c | ok 346, ref 76, p99 51.1 ms, 9.4 c / ok 334, ref 77, p99 3074.7 ms, 8.9 c |
| B while one export streams | ok 3222, ref 45, p99 12.0 ms, 7.4 c / ok 3409, ref 46, p99 10.1 ms, 7.2 c | ok 3244, ref 43, p99 12.8 ms, 7.7 c / ok 3586, ref 52, p99 10.9 ms, 7.0 c |
| D alone | ok 3232, ref 615, p99 13.0 ms, 4.7 c / ok 3510, ref 616, p99 12.5 ms, 4.7 c | ok 3706, ref 616, p99 11.8 ms, 4.8 c / ok 3558, ref 610, p99 12.5 ms, 4.5 c |
| D while optimize builds indexes | ok 182, ref 113, p99 42.0 ms, 7.7 c / ok 180, ref 114, p99 45.9 ms, 7.5 c | ok 253, ref 111, p99 27.5 ms, 6.9 c / ok 164, ref 95, p99 44.0 ms, 7.0 c |
| D while one export streams | ok 2222, ref 368, p99 8.4 ms, 4.4 c / ok 1959, ref 276, p99 7.8 ms, 4.2 c | ok 1878, ref 261, p99 6.9 ms, 4.2 c / ok 1921, ref 262, p99 7.2 ms, 4.1 c |
| F alone | ok 5016, ref 3433, p99 20.6 ms, 12.2 c / ok 5407, ref 3479, p99 20.1 ms, 11.7 c | ok 6134, ref 3546, p99 17.1 ms, 11.7 c / ok 5408, ref 3496, p99 18.9 ms, 11.5 c |
| F while optimize builds indexes | ok 512, ref 592, p99 47.9 ms, 11.2 c / ok 457, ref 502, p99 46.3 ms, 10.5 c | ok 766, ref 948, p99 34.0 ms, 8.9 c / ok 442, ref 512, p99 43.4 ms, 10.9 c |
| F while one export streams | ok 4823, ref 758, p99 30.8 ms, 8.9 c / ok 8518, ref 2077, p99 28.0 ms, 8.3 c | ok 7156, ref 1112, p99 25.0 ms, 9.0 c / ok 9759, ref 2210, p99 24.0 ms, 8.3 c |
| G alone | ok 4031, ref 0, p99 21.2 ms, 6.2 c / ok 3912, ref 0, p99 23.4 ms, 6.1 c | ok 4669, ref 0, p99 18.3 ms, 6.3 c / ok 4619, ref 0, p99 18.7 ms, 6.2 c |
| G while optimize builds indexes | ok 286, ref 59, p99 53.6 ms, 5.5 c / ok 409, ref 61, p99 39.8 ms, 5.9 c | ok 272, ref 60, p99 38.7 ms, 5.8 c / ok 307, ref 58, p99 72.4 ms, 6.9 c |
| G while one export streams | ok 2719, ref 45, p99 15.7 ms, 5.0 c / ok 2941, ref 39, p99 11.7 ms, 5.2 c | ok 2828, ref 40, p99 12.1 ms, 5.2 c / ok 3076, ref 40, p99 11.5 ms, 5.3 c |

## Two scenarios re-run to size the noise

`after` r2 scenario B showed one outlier (3,105 reads alone against about 5,600; p99 3,075 ms during the optimize at 6.8 cores): the host delivered fewer cores in that run. Three interleaved reruns per side of B and four of A (`rerunB.txt`, `rerunA.txt`) show it does not recur:

| scenario, window | before (reruns) | after (reruns) |
|---|---|---|
| A alone | reads ok [6109, 6004, 5897, 5728]; refused [0, 0, 0, 0]; p99 ms [14.7, 14.8, 16.9, 15.4]; median p99 15.1 | reads ok [6484, 5702, 6248, 5817]; refused [0, 0, 0, 0]; p99 ms [14.1, 15.5, 14.8, 16.0]; median p99 15.2 |
| A while optimize builds indexes | reads ok [773, 635, 576, 762]; refused [0, 0, 0, 0]; p99 ms [40.7, 52.8, 57.5, 54.6]; median p99 53.7 | reads ok [689, 801, 776, 691]; refused [0, 0, 0, 0]; p99 ms [57.7, 44.5, 41.2, 48.3]; median p99 46.4 |
| A while one export streams | reads ok [3601, 3577, 3725, 3659]; refused [0, 0, 0, 0]; p99 ms [10.3, 11.9, 9.9, 10.2]; median p99 10.2 | reads ok [3697, 3599, 3711, 3537]; refused [0, 0, 0, 0]; p99 ms [9.4, 10.3, 9.8, 10.9]; median p99 10.1 |
| B alone | reads ok [5983, 5441, 6313]; refused [0, 0, 0]; p99 ms [15.6, 18.1, 14.1]; median p99 15.6 | reads ok [5732, 6204, 6407]; refused [0, 0, 0]; p99 ms [16.6, 14.4, 14.2]; median p99 14.4 |
| B while optimize builds indexes | reads ok [338, 466, 549]; refused [76, 68, 64]; p99 ms [50.5, 36.4, 37.9]; median p99 37.9 | reads ok [383, 322, 416]; refused [72, 75, 72]; p99 ms [57.4, 54.1, 51.3]; median p99 54.1 |
| B while one export streams | reads ok [3389, 3477, 3485]; refused [49, 45, 48]; p99 ms [9.9, 9.6, 9.7]; median p99 9.7 | reads ok [3227, 3532, 3468]; refused [51, 47, 46]; p99 ms [11.8, 9.3, 10.0]; median p99 10.0 |
