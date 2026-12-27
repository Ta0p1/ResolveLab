"""Console entry point: ``resolvelab casedesk ...`` for the benchmark, ``resolvelab durable ...``
for the durable-recovery environment, ``resolvelab proxy ...`` for the fault proxy, all else to
the original CLI.

The original ``cli.py`` is part of the locked v0.3/v0.4 source, so new commands are added
here instead of editing it.
"""

import sys


def main():
    try:
        dispatch()
    except SystemExit as exc:
        # Legacy subcommands use SystemExit(message) for invalid command lines.
        if not isinstance(exc.code, str):
            raise
        print(exc.code, file=sys.stderr)
        sys.exit(2)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Cannot complete command: {exc}", file=sys.stderr)
        sys.exit(2)


def dispatch():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        from . import __version__

        print(f"resolvelab {__version__}")
        return
    if argv[:1] == ["handoff"]:
        from .handoff_cli import main as handoff

        sys.exit(handoff(argv[1:]))
    if argv[:1] in (["demo"], ["init"], ["test"]):
        from .test_cli import main as test_cli

        sys.exit(test_cli(argv))
    if argv[:1] in (["validate"], ["suite"]):
        from .suite import main as suite

        sys.exit(suite(argv))
    if argv[:1] == ["pilot"]:
        from .pilot import main as pilot

        sys.exit(pilot(argv[1:]))
    if argv[:1] == ["casedesk"]:
        from .casedesk.cli import main as casedesk

        sys.exit(casedesk(argv[1:]))
    if argv[:1] == ["durable"]:
        from .durable.cli import main as durable

        sys.exit(durable(argv[1:]))
    if argv[:1] == ["commerce"]:
        from .transactions.cli import main as commerce

        sys.exit(commerce(argv[1:]))
    if argv[:1] == ["proxy"]:
        from .proxy.cli import main as proxy

        sys.exit(proxy(argv[1:]))
    if argv[:1] in ([], ["-h"], ["--help"]):
        print("Offline refund example: resolvelab demo")
        print("Replay recorded handoffs offline: resolvelab handoff --help")
        print("Create a scenario: resolvelab init")
        print("Run a scenario: resolvelab test --help")
        print("Offline validation: resolvelab validate scenarios/ --strict")
        print("Isolated CI suite: resolvelab suite --help")
        print("GPT pilot (offline preview): resolvelab pilot")
        print("CaseDesk benchmark commands: resolvelab casedesk --help")
        print("Durable recovery (crashes, restarts, races): resolvelab durable --help")
        print("PostgreSQL commerce checks: resolvelab commerce --help")
        print("Fault proxy for any HTTP service: resolvelab proxy --help\n")
    from .cli import main as legacy

    legacy()
