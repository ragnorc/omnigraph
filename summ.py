import json,glob,statistics as st,sys
rows=[]
for n in (100000,1000000,10000000):
  for mode in ('mixed','new'):
    for label in ('before','after'):
      fs=sorted(glob.glob(f'/tmp/bench/out/{label}-{mode}-{n}-*.json'))
      fs=[f for f in fs if not f.endswith('.meta.json')]
      if not fs: continue
      d=[json.load(open(f)) for f in fs]
      m=json.load(open(fs[0].replace('.json','.meta.json')))
      el=[x['elapsed_ms'] for x in d]; rss=[x['peak_rss_bytes'] for x in d]
      t=d[0]['storage']['table']
      rows.append(dict(n=n,op=m['mode'],label=label,reps=len(d),median_ms=round(st.median(el),1),min_ms=round(min(el),1),max_ms=round(max(el),1),peak_rss_mib=round(st.median(rss)/2**20,1),commits=m['commits_added'],files=m['files_added'],table_get=t['get'],table_head=t['head'],table_put=t['put']))
json.dump(rows,open('/tmp/bench/summary.json','w'),indent=1)
print('| rows in table | op | build | median ms (min-max) | peak RSS MiB | commits | files | table GETs |')
print('|---|---|---|---|---|---|---|---|')
for r in rows: print(f"| {r['n']:,} | {r['op']} | {r['label']} | {r['median_ms']} ({r['min_ms']}-{r['max_ms']}) | {r['peak_rss_mib']} | {r['commits']} | {r['files']} | {r['table_get']} |")
