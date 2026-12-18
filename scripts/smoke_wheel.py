"""Exercise the installed wheel from an empty directory, with no editable checkout."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


def verify(wheel, work):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    venv.create(work / "env", with_pip=True)
    bin_dir = work / "env" / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    cli = bin_dir / ("resolvelab.exe" if os.name == "nt" else "resolvelab")

    def run(*command, code=0):
        proc = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, timeout=240)
        if proc.returncode != code:
            raise RuntimeError(
                f"{command} returned {proc.returncode}, expected {code}\n{proc.stdout}\n{proc.stderr}"
            )
        return proc.stdout

    run(python, "-m", "pip", "install", "-c", ROOT / "constraints.txt", str(wheel) + "[pytest]")
    run(python, "-m", "pip", "check")
    run(
        python,
        "-c",
        "from resolvelab.casedesk.env import CaseDeskEnv; from resolvelab.providers import STUDY; assert CaseDeskEnv().specs and STUDY.is_file()",
    )
    run(cli, "casedesk", "run", "--episode", "test-test_conflict_rate-07", "--model", "teacher")
    run(cli, "durable", "run", "--episode", "durable-crash_before_after-00")
    run(cli, "init")
    run(cli, "init", code=2)
    for policy, amount, code in (("same-key", 10, 0), ("new-key", 20, 1), ("unverified", 10, 1)):
        summary = json.loads(
            run(
                cli,
                "test",
                "scenarios/refund.yaml",
                "--policy",
                policy,
                "--json",
                "--output",
                "result.json",
                "--junit",
                "result.xml",
                "--log",
                "run.jsonl",
                code=code,
            )
        )
        if summary["refunded_total"] != amount or summary != json.loads(
            (work / "result.json").read_text()
        ):
            raise RuntimeError(f"Unexpected refund result for {policy}")
        if ElementTree.parse(work / "result.xml").getroot().get("failures") != str(code):
            raise RuntimeError("Unexpected JUnit outcome")
        run(cli, "proxy", "grade", "run.jsonl", code=code)
    run(cli, "demo")
    run(
        cli,
        "casedesk",
        "eval",
        "--pool",
        "dev",
        "--model",
        "teacher",
        "--limit",
        "2",
        "--workers",
        "2",
        "--output",
        "dev.json",
    )
    run(cli, "casedesk", "check", "dev.json", "--model", "teacher", "--limit", "2", "--replay")
    run(cli, "casedesk", "check", "dev.json", "--model", "teacher", code=2)
    shutil.copyfile(ROOT / "examples" / "test_refund.py", work / "test_refund.py")
    run(python, "-m", "pytest", "test_refund.py", "-q")
    print(f"Verified {wheel.name} outside the checkout on Python {sys.version.split()[0]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="resolvelab-wheel-") as tmp:
        verify(args.wheel.resolve(strict=True), Path(tmp))


if __name__ == "__main__":
    main()
