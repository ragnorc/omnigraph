#!/usr/bin/env python3
"""Deterministic synthetic social graph (seed 42).
usage: gen.py OUTDIR N DEG
Person(pid,name,age 18..80,city c0..c99,score) ; Knows(src,dst,since) out-degree DEG, dst skewed (floor(N*u^2): hubs at low ids), deduped.
Emits og/{people,knows}.csv (omnigraph load csv) and relate/{people,knows}.csv (neo4j-admin import headers) and truth.json.
"""
import sys, os, json, numpy as np, pandas as pd
out, N, DEG = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
for d in ("og", "relate"): os.makedirs(f"{out}/{d}", exist_ok=True)
rng = np.random.default_rng(42)
pid = np.arange(N)
age = rng.integers(18, 81, N); city = rng.integers(0, 100, N); score = np.round(rng.random(N) * 100, 3)
src = np.repeat(pid, DEG)
dst = np.floor(N * rng.random(N * DEG) ** 2).astype(np.int64)
dst = np.where(dst == src, (dst + 1) % N, dst)
key = np.unique(src * N + dst); src, dst = key // N, key % N
since = rng.integers(2000, 2025, len(src))
P = pd.DataFrame({"pid": pid, "name": "p" + pd.Series(pid).astype(str), "age": age, "city": "c" + pd.Series(city).astype(str), "score": score})
K = pd.DataFrame({"src": src, "dst": dst, "since": since})
P.to_csv(f"{out}/og/people.csv", index=False); K.to_csv(f"{out}/og/knows.csv", index=False)
P.columns = ["pid:ID(Person)", "name:string", "age:int", "city:string", "score:float"]
K.columns = [":START_ID(Person)", ":END_ID(Person)", "since:int"]
P.to_csv(f"{out}/relate/people.csv", index=False); K.to_csv(f"{out}/relate/knows.csv", index=False)
json.dump({"N": N, "E": int(len(src))}, open(f"{out}/truth.json", "w"))
print(N, len(src))
