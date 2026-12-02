import json,glob,statistics as st,sys,os
OUT='/src/bench-bin/out'
def load(p): return json.load(open(p))
def rows(tag='s3'):
    res=[]
    for rtt in (0,20,'20bw'):
      for n in (100000,1000000,10000000):
        for op in ('mixed','mixedS','present','new'):
          for label in ('before','always','after'):
            fs=sorted(glob.glob(f'{OUT}/{tag}-{rtt}-{label}-{op}-{n}-?.json'))
            if not fs: continue
            el=[];tg=[];rss=[];gets=[];up=[];down=[];reqs=[]
            for f in fs:
                d=load(f); b=f[:-5]
                pre=load(b+'.proxy-pre.json'); post=load(b+'.proxy-post.json')
                el.append(d['elapsed_ms']); tg.append(d['storage']['table']['get']); rss.append(d['peak_rss_bytes'])
                g=post['requests'].get('GET',0)-pre['requests'].get('GET',0)
                gets.append(g); reqs.append(sum(post['requests'].values())-sum(pre['requests'].values()))
                down.append(post['bytes_down']-pre['bytes_down']); up.append(post['bytes_up']-pre['bytes_up'])
            res.append(dict(rtt=rtt,n=n,op=op,label=label,reps=len(fs),ms=round(st.median(el)),rss=round(st.median(rss)/2**20),table_get=round(st.median(tg)),http_get=round(st.median(gets)),http_req=round(st.median(reqs)),down_mib=round(st.median(down)/2**20,1),up_mib=round(st.median(up)/2**20,1)))
    return res
if __name__=='__main__':
    r=rows(); json.dump(r,open('/src/bench-bin/s3-summary.json','w'),indent=1)
    print('| RTT ms | rows | op | build | ms | peak RSS MiB | table GETs | HTTP GETs | HTTP requests | MiB down | MiB up |'); print('|---|---|---|---|---|---|---|---|---|---|---|')
    for x in r: print(f"| {x['rtt']} | {x['n']:,} | {x['op']} | {x['label']} | {x['ms']} | {x['rss']} | {x['table_get']} | {x['http_get']} | {x['http_req']} | {x['down_mib']} | {x['up_mib']} |")
