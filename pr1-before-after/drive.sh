#!/bin/bash
# usage: drive.sh SIDE   (SIDE = before|after)   one repetition of both instruments
SIDE=$1; REP=$2
W=/src/resources/work/pr1
cd /src/omnigraph
export OMNIGRAPH_BIN_DIR=/src/resources/work/$SIDE-bin
if [ $SIDE = before ]; then S=/tmp/before-scripts; CPU=OMNIGRAPH_CPU_THREADS; CLAIM=OMNIGRAPH_COMPUTE_INFLIGHT_MAX; BATCH=OMNIGRAPH_BULK_COMPUTE_MAX
else S=scripts; CPU=OMNIGRAPH_CPU_CORES; CLAIM=OMNIGRAPH_CPU_CLAIM_CORES; BATCH=OMNIGRAPH_BATCH_CPU_CLAIM_CORES; fi
D=$W/$SIDE-cpu
[ -d $D ] || python3 $S/measure-cpu-budget.py prepare --dir $D --rows 1500000 >/dev/null 2>&1
echo "## $SIDE rep $REP: measure-cpu-budget.py (1.5M unindexed rows, contains scan, 10 s)"
python3 $S/measure-cpu-budget.py run --dir $D --label "unset, 12 clients" --clients 12 --seconds 10 2>&1 | tail -1
python3 $S/measure-cpu-budget.py run --dir $D --label "$CPU=4 only, 12 clients" --clients 12 --seconds 10 --env $CPU=4 2>&1 | tail -1
python3 $S/measure-cpu-budget.py run --dir $D --label "$CLAIM=4 only, 12 clients" --clients 12 --seconds 10 --env $CLAIM=4 2>&1 | tail -1
python3 $S/measure-cpu-budget.py run --dir $D --label "$CPU=4 and $CLAIM=4, 12 clients" --clients 12 --seconds 10 --env $CPU=4 --env $CLAIM=4 2>&1 | tail -1
python3 $S/measure-cpu-budget.py run --dir $D --label "$CLAIM=4, 4 clients" --clients 4 --seconds 10 --env $CLAIM=4 2>&1 | tail -1
[ -d $W/$SIDE-cc/data ] || python3 $S/measure-compute-classes.py prepare --dir $W/$SIDE-cc --rows 600000 --dim 64 >/dev/null 2>&1
echo "## $SIDE rep $REP: measure-compute-classes.py (600k rows x 64-d; reads by key; optimize and export in the background)"
run() { label=$1; clients=$2; shift 2
  python3 $S/measure-compute-classes.py run --dir $W/$SIDE-cc --rows 600000 --dim 64 --label "$label" --clients $clients --baseline-seconds 8 --export "$@" 2>&1 | grep -v "optimize tables"; echo; }
run "A unlimited, 8 clients" 8
run "B $CLAIM=8, 8 clients" 8 --env $CLAIM=8
run "D $CLAIM=4, 8 clients" 8 --env $CLAIM=4
run "F $CLAIM=8, 32 clients" 32 --env $CLAIM=8
run "G $CLAIM=8 $CPU=4, 8 clients" 8 --env $CLAIM=8 --env $CPU=4
