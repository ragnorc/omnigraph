import sys
# usage: gen.py START COUNT PREFIX > out.jsonl  (node Item rows)
start, count, tag = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
w = sys.stdout.write
for i in range(start, start + count):
    w('{"type":"Item","data":{"slug":"item-%08d","title":"%s %d","n":%d}}\n' % (i, tag, i, i % 1000))
