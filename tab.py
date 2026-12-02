import json,sys,statistics as st,collections
def load(f):
    d=collections.defaultdict(list)
    for l in open(f):
        lab,kind,js=l.split(' ',2); j=json.loads(js); d[(kind,j['q'],j['threads'])].append(j)
    return d
b=load('res_before.txt'); a=load('res_after.txt')
def cell(r,k): v=[x[k] for x in r]; return st.median(v),min(v),max(v)
out=[]
out.append('### Single-reader latency (µs, 100k nodes / 1.0M edges, indexed; median of 3 process p50s, range in brackets)\n')
out.append('| query | p50 before | p50 after | p95 before | p95 after | p99 before | p99 after |\n|---|---|---|---|---|---|---|')
for q in ('point','hop'):
    pass
names={('single','point',1):'point lookup',('single','hop',1):'1-hop / 2-hop (see below)'}
for key in sorted(b):
    if key[0]!='single': continue
    rb,ra=b[key],a[key]
    n=len(rb[0] and rb)  # unused
for (kind,q,t),rb in sorted(b.items()):
    if kind!='single': continue
    ra=a[(kind,q,t)]
def fmt(m): return f"{m[0]:.0f} ({m[1]:.0f}–{m[2]:.0f})"
# single: three queries distinguished by n
single={}
for l,f in (('b','res_before.txt'),('a','res_after.txt')):
    for line in open(f):
        lab,kind,js=line.split(' ',2)
        if kind!='single': continue
        j=json.loads(js); single.setdefault((l,j['n']),[]).append(j)
for n,name in ((4000,'point lookup by key'),(1500,'1-hop (distinct count)'),(600,'2-hop (distinct count)')):
    rb,ra=single[('b',n)],single[('a',n)]
    out.append(f"| {name} | {fmt(cell(rb,'p50_us'))} | {fmt(cell(ra,'p50_us'))} | {fmt(cell(rb,'p95_us'))} | {fmt(cell(ra,'p95_us'))} | {fmt(cell(rb,'p99_us'))} | {fmt(cell(ra,'p99_us'))} |")
for q,title in (('point','point lookup by key'),('hop','2-hop')):
    out.append(f"\n### Reader concurrency, {title}: throughput q/s and p50 / p99 latency µs (median of 3 processes)\n")
    out.append('| threads | q/s before | q/s after | speed-up | p50 before | p50 after | p99 before | p99 after |\n|---|---|---|---|---|---|---|---|')
    for t in (1,2,4,8,16):
        rb,ra=b[('conc',q,t)],a[('conc',q,t)]
        qb,qa=st.median(x['qps'] for x in rb),st.median(x['qps'] for x in ra)
        out.append(f"| {t} | {qb:.0f} | {qa:.0f} | {qa/qb:.2f}x | {st.median(x['p50_us'] for x in rb):.0f} | {st.median(x['p50_us'] for x in ra):.0f} | {st.median(x['p99_us'] for x in rb):.0f} | {st.median(x['p99_us'] for x in ra):.0f} |")
print('\n'.join(out))
