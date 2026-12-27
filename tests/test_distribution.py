"""Release checks with a simulated package index. Never publish from a test."""

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_distribution as release  # noqa: E402


def test_distribution_directory_must_have_both_files_and_nothing_else(tmp_path):
    wheel = tmp_path / "resolvelab-0.6.0-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    with pytest.raises(ValueError, match="exactly"):
        release.hashes(tmp_path, "0.6.0")
    source = tmp_path / "resolvelab-0.6.0.tar.gz"
    source.write_bytes(b"source")
    assert release.hashes(tmp_path, "0.6.0") == {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (wheel, source)
    }
    (tmp_path / "old.whl").write_bytes(b"stale")
    with pytest.raises(ValueError, match="exactly"):
        release.hashes(tmp_path, "0.6.0")


def test_index_must_serve_the_same_bytes_as_the_builder(monkeypatch):
    expected = {"package.whl": hashlib.sha256(b"verified").hexdigest()}
    url = "https://test-files.pythonhosted.org/packages/package.whl"
    upload = {"filename": "package.whl", "digests": {"sha256": expected["package.whl"]}, "url": url}
    served = b"verified"

    def open_fixture(request, *, timeout):
        if request == "https://test.pypi.org/pypi/resolvelab/0.6.0/json":
            return io.BytesIO(json.dumps({"urls": [upload]}).encode())
        assert request == url
        return io.BytesIO(served)

    monkeypatch.setattr(release, "urlopen", open_fixture)
    release.verify_index("testpypi", "0.6.0", expected)
    upload["yanked"] = True
    with pytest.raises(ValueError, match="yanked"):
        release.verify_index("testpypi", "0.6.0", expected)
    upload["yanked"] = False
    upload["url"] = url.replace("test-files", "files")
    with pytest.raises(ValueError, match="Unexpected distribution"):
        release.verify_index("testpypi", "0.6.0", expected)
    upload["url"] = url
    served = b"changed"
    with pytest.raises(ValueError, match="Downloaded"):
        release.verify_index("testpypi", "0.6.0", expected)
    upload["digests"]["sha256"] = "other"
    with pytest.raises(ValueError, match="metadata"):
        release.verify_index("testpypi", "0.6.0", expected)
