"""Build an allowlisted, credential-free archive for a second Linux machine."""

import argparse
import gzip
import hashlib
import io
import tarfile
from pathlib import Path

from . import host

ROOT = Path(__file__).resolve().parents[2]
FILES = {
    "host.py": "benchmarks/chain/host.py",
    "node.py": "benchmarks/continuity/node.py",
    "bank.py": "benchmarks/relay/bank.py",
    "worker.py": "benchmarks/handoff/worker.py",
    "LICENSE": "LICENSE",
}

GUIDE = """ResolveLab inventory host

Use a disposable Linux guest or Linux laptop with Python 3.11 or newer
and sqlite3. Windows users can run these commands in a WSL2 Linux shell.
Use a private, empty directory. No package installation or model keys
are required.

    sha256sum -c SHA256SUMS
    python3 -E -s -B host.py stock

Keep the READY record private. The process uses a temporary SQLite directory
and binds to loopback port 9050. Forward only through an authenticated SSH
connection from the controller. Verify the host key and keep the tunnel open
for the duration of the study. The tunnel must end in the same network
namespace as the process. Use Ctrl+C after the last study job completes.
Restarting generates a new nonce. Never publish live configuration files.
"""


def payload():
    data = {name: (ROOT / path).read_text(encoding="utf8").encode() for name, path in FILES.items()}
    data["README.txt"] = GUIDE.encode()
    data["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(data.items())
    ).encode()
    return data


def build(path):
    data = payload()
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for name, content in sorted(data.items()):
                info = tarfile.TarInfo(name)
                info.mode = 0o600
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
    print("archive", hashlib.sha256(path.read_bytes()).hexdigest())
    print("service", host.fingerprint())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    build(parser.parse_args().archive)
