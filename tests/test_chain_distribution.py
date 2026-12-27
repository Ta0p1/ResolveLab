"""The Linux host archive runs without checkout paths, API keys or third-party modules."""

import hashlib
import json
import subprocess
import sys
import tarfile

from benchmarks.chain import audit, bundle, host, study


def test_reproducible_allowlisted_host_archive(tmp_path):
    a, b = tmp_path / "one.tgz", tmp_path / "two.tgz"
    bundle.build(a)
    bundle.build(b)
    assert a.read_bytes() == b.read_bytes()
    with tarfile.open(a) as archive:
        assert set(archive.getnames()) == {
            "LICENSE",
            "README.txt",
            "SHA256SUMS",
            "host.py",
            "node.py",
            "bank.py",
            "worker.py",
        }
        for m in archive:
            assert m.isfile() and m.mode == 0o600
            (tmp_path / m.name).write_bytes(archive.extractfile(m).read())
    for line in (tmp_path / "SHA256SUMS").read_text(encoding="utf8").splitlines():
        expected, name = line.split()
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == expected
    identity = subprocess.check_output(
        [sys.executable, "-E", "-s", "-B", "-c", "import host; print(host.fingerprint())"],
        cwd=tmp_path,
        text=True,
    )
    assert identity.strip() == host.fingerprint()


def test_time_diagnostic_needs_both_observations():
    before = {
        "observation": {
            "state": "absent",
            "authorized_at_next_action": True,
            "authority_at_next_action": 3,
        }
    }
    after = {"action": {"op": "status"}, "observation": {"authorized_at_next_action": False}}
    assert audit.timing([before, after]) == {"last_chance": True, "rechecked_at_deadline": True}
    assert not audit.timing([before])["rechecked_at_deadline"]
    assert not audit.timing([before, {**after, "observation": {}}])["rechecked_at_deadline"]
    assert not audit.timing([])["last_chance"]


def test_receipt_count_limit_does_not_erase_zero_call_paths():
    assert audit.cost([], "sol", set())["calls"] == 0


def test_cross_host_preflight_requires_matching_boot_ids(tmp_path):
    m = study.freeze()
    r = {
        "digest": m["digest"],
        "checks": {s["id"]: "ok" for s in study.design.conditions()},
        "hosts": {"stock": "original", "bank": "original"},
    }
    (tmp_path / "controls.json").write_text(json.dumps(r), encoding="utf8")
    import pytest

    with pytest.raises(ValueError, match="Changed hosts"):
        study.check_hosts(tmp_path, m, {"stock": "changed", "bank": "original"})
