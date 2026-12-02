import sys
# gen2.py MODE N  -> 8192-row batch for a table of N existing rows (ids 0..N-1)
# mixed: 4096 existing ids spread evenly (retitled) + 4096 new ids; new: 8192 new ids
mode, n = sys.argv[1], int(sys.argv[2])
w = sys.stdout.write
def row(i, tag): w('{"type":"Item","data":{"slug":"item-%08d","title":"%s %d","n":%d}}\n' % (i, tag, i, (i+1) % 1000))
if mode == "mixed":
    step = max(1, n // 4096)
    for k in range(4096): row(k * step, "upd")
    for k in range(4096): row(n + k, "new")
else:
    for k in range(8192): row(n + k, "new")
