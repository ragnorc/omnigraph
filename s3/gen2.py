import sys
# gen2.py MODE N : 8192-row batches against a table holding ids 0..N-1
mode, n = sys.argv[1], int(sys.argv[2])
w = sys.stdout.write
def row(i, tag): w('{"type":"Item","data":{"slug":"item-%08d","title":"%s %d","n":%d}}\n' % (i, tag, i, (i+1) % 1000))
step = max(1, n // 8192)
if mode == "mixed":
    for k in range(4096): row(k * (n // 4096), "upd")
    for k in range(4096): row(n + k, "new")
elif mode == "mixedS":
    for k in range(128): row(k * (n // 128), "upd")
    for k in range(128): row(n + k, "new")
elif mode == "presentS":
    for k in range(256): row(k * (n // 256), "upd")
elif mode == "present":
    for k in range(8192): row(k * step, "upd")
else:
    for k in range(8192): row(n + k, "new")
