"""Offline replay of the bundled two-transfer study. No live-provider command surface."""

import argparse
import sys
import tempfile
from pathlib import Path


def engine():
    # The frozen studies import each other as benchmarks.*. Keep those names
    # scoped to the replay command, never to the global installation.
    package = Path(__file__).resolve().parent
    root = package / "_replay"
    if not root.is_dir() and package.parent.name == "src":
        root = package.parents[1]
    expected = root / "benchmarks" / "__init__.py"
    if not expected.is_file():
        raise RuntimeError("Missing bundled handoff engine. Reinstall ResolveLab.")
    sys.path.insert(0, str(root))
    try:
        import benchmarks

        if Path(benchmarks.__file__ or "").resolve() != expected:
            raise RuntimeError("Conflicting benchmarks package. Run in a fresh interpreter.")
        from benchmarks.replication import evidence, parity
    finally:
        sys.path.pop(0)
    return evidence, parity


def main(argv):
    parser = argparse.ArgumentParser(
        prog="resolvelab handoff",
        description="Replay the bundled decisions on temporary local services. No API keys required.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true", help="Sample 18 paths without scoring (default)")
    mode.add_argument("--full", action="store_true", help="Replay and verify all 1,728 paths")
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    parser.add_argument(
        "--report", type=Path, help="New directory for verified --full tables and scores"
    )
    args = parser.parse_args(argv)
    dest = args.report
    if dest is not None:
        if not args.full:
            parser.error("--report requires --full")
        if dest.exists() or dest.is_symlink():
            parser.error("Choose a new report directory")
    evidence, parity = engine()
    try:
        packet = parity.checked_packet()
        if not args.full:
            evidence.verify(packet, args.workers, smoke=True)
            return 0
        if dest is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as tmp:
            folder = Path(tmp) / "report"
            evidence.verify(packet, args.workers, out=folder)
            parity.check(folder)
            if dest is not None:
                if dest.exists() or dest.is_symlink():
                    raise FileExistsError("Report destination already exists")
                folder.rename(dest)
        print("Matched both tables and all scores. No model calls.")
        return 0
    except (KeyError, TypeError, IndexError, StopIteration) as exc:
        raise ValueError("Invalid bundled handoff data") from exc
