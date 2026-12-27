"""The public CLI exposes only offline replay and publishes verified reports."""

import json
from unittest.mock import Mock

import pytest

from resolvelab import handoff_cli


def test_smoke_is_default_and_cannot_write_scores(tmp_path, monkeypatch):
    engine, parity = Mock(), Mock()
    monkeypatch.setattr(handoff_cli, "engine", lambda: (engine, parity))
    assert handoff_cli.main([]) == 0
    engine.verify.assert_called_once_with(parity.checked_packet.return_value, 4, smoke=True)
    for argv in (["--report", str(tmp_path / "report")], ["--workers", "0"], ["--nodes", "x"]):
        with pytest.raises(SystemExit) as err:
            handoff_cli.main(argv)
        assert err.value.code == 2
    engine.verify.assert_called_once()
    assert not list(tmp_path.iterdir())


def test_full_report_is_only_visible_after_verification(tmp_path, monkeypatch):
    engine, parity = Mock(), Mock()
    monkeypatch.setattr(handoff_cli, "engine", lambda: (engine, parity))
    dest = tmp_path / "result"

    def simulate(packet, workers, out):
        assert not dest.exists()
        out.mkdir()
        (out / "summary.json").write_text('{"ok":true}', encoding="utf8")

    engine.verify.side_effect = simulate
    parity.check.side_effect = ValueError("Changed rows or scores")
    args = ["--full", "--report", str(dest)]
    with pytest.raises(ValueError, match="Changed rows"):
        handoff_cli.main(args)
    assert not list(tmp_path.iterdir())
    parity.check.side_effect = None
    assert handoff_cli.main(args) == 0
    with pytest.raises(SystemExit) as exc:
        handoff_cli.main(args)
    assert exc.value.code == 2
    assert json.loads((dest / "summary.json").read_text(encoding="utf8")) == {"ok": True}
    assert engine.verify.call_count == 2
