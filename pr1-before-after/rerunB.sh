#!/bin/bash
W=/src/resources/work/pr1; cd /src/omnigraph
for i in 1 2 3; do for SIDE in before after; do
  export OMNIGRAPH_BIN_DIR=/src/resources/work/$SIDE-bin
  if [ $SIDE = before ]; then S=/tmp/before-scripts; CLAIM=OMNIGRAPH_COMPUTE_INFLIGHT_MAX; else S=scripts; CLAIM=OMNIGRAPH_CPU_CLAIM_CORES; fi
  echo "## $SIDE rerun $i"
  python3 $S/measure-compute-classes.py run --dir $W/$SIDE-cc --rows 600000 --dim 64 --label "B $CLAIM=8, 8 clients" --clients 8 --baseline-seconds 8 --export --env $CLAIM=8 2>&1 | grep -v "optimize tables"
done; done > $W/rerunB.txt 2>&1
echo ALL > $W/rerunB.done
