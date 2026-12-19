"""Resume a frozen path lane after service disconnects, preserving every provider decision."""

import argparse
import time
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from . import episode, network, study


def guarded(job, lead, journal, *, nodes):
    # Rebuild from the beginning with a fresh private ledger. Never retry a remote
    # write inside the same namespace or bypass a pending provider reservation.
    # Completed paths cannot issue a model call. Re-verify them on the reference
    # implementation to avoid exhausting ephemeral TCP ports during restarts.
    if getattr(journal, "provider", True) is None:
        return episode.receiver(job, lead, journal, None)
    for attempt in range(6):
        try:
            return episode.receiver(job, lead, journal, nodes)
        except OSError as err:
            transient = (
                isinstance(err, (ConnectionError, TimeoutError))
                or getattr(err, "winerror", None) == 10048
            )
            if not transient or journal.problem or attempt == 5:
                raise
            for i in range(1, journal.index + 1):
                path = journal.folder / f"call-{i:02}.json"
                if not path.is_file() or "usage" not in study.common.meter.load(path):
                    raise RuntimeError("Unsettled model decision") from err
            print("Rebuilding", job["name"], journal.index, type(err).__name__, attempt + 1, flush=True)
            journal.index = 0
            time.sleep(0.25 * 2**attempt)
    raise RuntimeError("Reconstruction exhausted")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--lane", required=True, choices=study.design.MODELS)
    p.add_argument("--nodes", type=Path, required=True)
    p.add_argument("--cap-cents", type=int, required=True)
    p.add_argument("--workers", type=int, default=4, choices=range(1, 13))
    a = p.parse_args()
    m = study.verify(a.folder)
    nodes, hosts = network.connect(a.nodes)
    runner = SimpleNamespace(receiver=partial(guarded, nodes=nodes))
    with study.common.meter.live_lock(a.folder / a.lane):
        study.common.run_batch(
            a.folder,
            m,
            a.lane,
            "paths",
            a.workers,
            a.cap_cents,
            runner=runner,
            check_controls=partial(study.check, hosts=hosts),
        )


if __name__ == "__main__":
    main()
