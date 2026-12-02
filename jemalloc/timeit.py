import sys,os,resource,subprocess,time
t=time.time(); p=subprocess.run(sys.argv[2:],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); w=time.time()-t
r=resource.getrusage(resource.RUSAGE_CHILDREN)
print(f"{sys.argv[1]} rc={p.returncode} wall={w:.2f}s user={r.ru_utime:.1f}s sys={r.ru_stime:.1f}s maxrss_mb={r.ru_maxrss//1024}")
