"""Exercise the Bruin Python asset on fresh graphs without using a configured target."""

import os
import subprocess
import unittest

from test_replica import ROOT, Delivery, person, sample


class Pipeline(Delivery):
    def run_pipeline(self):
        subprocess.run(
            [
                "bruin",
                "run",
                "--config-file",
                str(ROOT / "bruin.example.yml"),
                "./pipeline",
            ],
            cwd=ROOT,
            check=True,
            env={
                **os.environ,
                "BRUIN_TELEMETRY_OPTOUT": "1",
                "OMNIGRAPH_REPLICA_CONFIG": str(self.work / "replica.toml"),
            },
            timeout=240,
        )

    def test_bruin(self):
        (self.work / "replica.toml").write_text(
            f"""journal = '{self.path}'
schema = '{ROOT / "graph.pg"}'
clear = '{ROOT / "clear.gq"}'
[source]
target = '{self.source.target}'
[destination]
target = '{self.target.target}'
[limits]
page_size = 1
"""
        )
        self.write(self.source, *sample())
        self.run_pipeline()
        self.assertEqual(len(self.verify()), 4)
        self.write(self.source, person("new"))
        self.run_pipeline()
        self.assertEqual(len(self.verify()), 5)


if __name__ == "__main__":
    unittest.main(defaultTest="Pipeline.test_bruin")
