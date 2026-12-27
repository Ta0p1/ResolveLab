"""Check release names, tag and checksums. Optionally verify the uploaded bytes."""

import argparse
import hashlib
import json
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def hashes(directory, version):
    expected = {f"resolvelab-{version}.tar.gz", f"resolvelab-{version}-py3-none-any.whl"}
    if {p.name for p in directory.iterdir()} != expected:
        raise ValueError("Expected exactly one source distribution and one matching universal wheel")
    return {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in sorted(expected)
    }


def verify_index(index, version, expected):
    host = {"testpypi": "test.pypi.org", "pypi": "pypi.org"}[index]
    for attempt in range(12):
        try:
            with urlopen(f"https://{host}/pypi/resolvelab/{version}/json", timeout=20) as response:
                files = json.load(response)["urls"]
            if set(expected).issubset({f["filename"] for f in files}):
                break
        except HTTPError as exc:
            if exc.code != 404:
                raise
        if attempt != 11:
            time.sleep(5)
    else:
        raise RuntimeError(f"Missing release files on {host}")
    if len(files) != len(expected) or {f["filename"]: f["digests"]["sha256"] for f in files} != expected:
        raise ValueError("Index metadata differs from the build")
    file_host = "test-files.pythonhosted.org" if index == "testpypi" else "files.pythonhosted.org"
    for file in files:
        if file.get("yanked"):
            raise ValueError("Release file was yanked")
        parts = urlsplit(file["url"])
        if parts.scheme != "https" or parts.netloc != file_host:
            raise ValueError("Unexpected distribution URL")
        with urlopen(file["url"], timeout=60) as response:
            if hashlib.file_digest(response, "sha256").hexdigest() != expected[file["filename"]]:
                raise ValueError("Downloaded file differs from the build")
    print(f"Verified distributions on {host}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tag")
    parser.add_argument("--index", choices=["testpypi", "pypi"])
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if args.tag is not None and args.tag != "v" + version:
        parser.error("Tag and project version disagree")
    expected = hashes(args.directory, version)
    for name, sha in expected.items():
        print(f"{sha}  {name}")
    if args.index:
        verify_index(args.index, version, expected)


if __name__ == "__main__":
    main()
