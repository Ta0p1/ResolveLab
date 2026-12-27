"""Check a complete replay against the published two-machine results without network access."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.handoff.episode import unique_fields

from . import evidence, report, study

ARTIFACTS = Path(__file__).resolve().parents[2] / "artifacts" / "v0.8"


def read(path):
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_fields)


def fingerprint(folder, matrix):
    summary = read(folder / "summary.json")
    require(summary["matrix"] == matrix["digest"], "Wrong score matrix")
    # Private inference reports have a separate usage section, absent from offline reports.
    summary.pop("usage", None)
    result = {"scores": study.digest(summary)}
    for stage in ("sources", "paths"):
        path = folder / f"{stage}.csv"
        with path.open(encoding="utf8", newline="") as stream:
            names = [row["name"] for row in csv.DictReader(stream)]
        expected = [job["name"] for job in matrix["plan"][stage]]
        require(names == expected, "Missing or reordered " + stage)
        result[stage] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def checked_packet():
    """Bind even a partial replay to the independent published decision digest."""
    m = study.freeze()
    published = read(ARTIFACTS / "cross-host.json")
    require(published["format"] == 1 and published["matrix"] == m["digest"], "Wrong protocol")
    packet = evidence.read(ARTIFACTS / "replication.jsonl", m)
    require(study.digest(list(packet.values())) == published["decisions"], "Changed decisions")
    return ARTIFACTS / "replication.jsonl"


def check(folder, controls=None):
    checked_packet()
    m = study.freeze()
    published = read(ARTIFACTS / "cross-host.json")
    require(fingerprint(folder, m) == published["replay"], "Changed rows or scores")
    if controls is not None:
        data = read(controls)
        report.validate_controls(data, m)
        require(study.digest(data["checks"]) == published["controls"], "Changed control results")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, help="Directory containing a complete replay report")
    p.add_argument("--controls", type=Path, help="Optional remote controls.json, kept private")
    args = p.parse_args()
    check(args.folder, args.controls)
    print("Matched the recorded decisions, both ordered tables and all scores.")
    if args.controls:
        print("Matched the remote control pairs.")


if __name__ == "__main__":
    main()
