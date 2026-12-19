"""Verify a reset service and exactly one ledger entry per isolated worker."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def check(repeats):
    with tempfile.TemporaryDirectory(prefix="rl-isolation-") as folder:
        root = Path(folder)
        shutil.copyfile(
            Path(__file__).resolve().parents[1] / "examples" / "my_agent.py", root / "my_agent.py"
        )

        def run(*args):
            subprocess.run(
                [sys.executable, "-m", "resolvelab", *args], cwd=root, check=True, timeout=600
            )

        run("init")
        run(
            "suite",
            "scenarios",
            "--strict",
            "--agent",
            "my_agent:agent",
            "--repeat",
            str(repeats),
            "--output",
            "report.json",
            "--junit",
            "report.xml",
        )
        rows = json.loads((root / "report.json").read_text(encoding="utf-8"))["cases"]
        if (
            len(rows) != repeats
            or len({r["case_id"] for r in rows}) != repeats
            or len({r["definition_sha256"] for r in rows}) != 1
        ):
            raise RuntimeError("Incomplete or unstable case identity")
        for row in rows:
            if (
                row["gate"],
                row["confirmed_commits"],
                row["refunded_total"],
                row["requests"],
                row["faults"],
            ) != ("PASS", 1, 10, 4, {"lost_ack": 1}):
                raise RuntimeError("Isolation check failed")
    print(platform.system(), platform.python_version(), repeats, "isolated processes passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=50)
    check(parser.parse_args().repeat)
