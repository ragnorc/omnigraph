"""@bruin
name: graph_replica
type: python
@bruin"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from replica import run_config  # noqa: E402

if __name__ == "__main__":
    config = Path(os.environ["OMNIGRAPH_REPLICA_CONFIG"])
    if not config.is_absolute():
        raise ValueError("OMNIGRAPH_REPLICA_CONFIG must be an absolute path")
    print("new source commits", run_config(config))
