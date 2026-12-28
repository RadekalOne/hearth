"""Build once from the staged offline directory. Verification never imports trial code."""
import argparse
import hashlib
from importlib.metadata import distributions
import json
from pathlib import Path
import platform
import sqlite3
import ssl
from zipfile import ZipFile, ZipInfo


FILES = """assignment.py connector.py dispatch_once.py supervised.py trial_https.py
work.py librarian.py hosted-prompt.txt trial-profile.json freeze.py
test_assignment.py test_connector.py test_dispatch_once.py test_grading.py
test_https.py test_tls.py test_freeze.py series.py test_series.py protocol.md""".split()
PINNED = {
    "work.py": "754d119852b136105a8341fd06bbd34e126b2a53a1576318eea2a52127b82128",
    "librarian.py": "c6e4a14b0e40673a3c7ffdc913ae38670f5185b2cf920c012c51629aec6772bc",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def snapshot(root, reproduce=False):
    data = {}
    for name in FILES:
        if reproduce and name in PINNED:
            import subprocess
            blob = "a66bb0f47fb610e5d9c575d240fa700c01a22f85:mcp/memory/" + name
            data[name] = subprocess.check_output(["git","cat-file","blob",blob], cwd=root)
        else:
            data[name] = (root/name).read_bytes()
    for name, pin in PINNED.items():
        if digest(data[name]) != pin:
            raise ValueError("Hearth source drift: " + name)
    if reproduce:
        data["offline-environment.json"] = (root/"offline-environment.json").read_bytes()
        if encode({k:digest(v) for k,v in data.items()}) != (root/"sha256.json").read_bytes():
            raise ValueError("Recorded inputs changed")
        return data
    data["offline-environment.json"] = encode({
        "python": platform.python_version(), "architecture": platform.machine(),
        "platform": platform.system(), "openssl": ssl.OPENSSL_VERSION,
        "sqlite": sqlite3.sqlite_version,
        "packages": sorted((d.metadata["Name"], d.version) for d in distributions()),
    })
    return data


def pack(path, data):
    manifest = {k: digest(v) for k, v in data.items()}
    with ZipFile(path, "x") as archive:
        for name, value in sorted({**data, "sha256.json": encode(manifest)}.items()):
            info = ZipInfo(name)
            info.create_system = 3  # fixed ZIP origin on Windows and Linux
            archive.writestr(info, value)
    return digest(path.read_bytes())


def verify(path, expected):
    from io import BytesIO
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError("Unexpected package fingerprint")
    with ZipFile(BytesIO(raw)) as archive:
        names = FILES + ["offline-environment.json", "sha256.json"]
        if sorted(archive.namelist()) != sorted(names):
            raise ValueError("Unexpected file set")
        manifest = json.loads(archive.read("sha256.json"))
        if manifest != {k: digest(archive.read(k)) for k in names[:-1]}:
            raise ValueError("Manifest mismatch")
        return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--build", action="store_true")
    action.add_argument("--verify", metavar="EXPECTED_SHA256")
    action.add_argument("--reproduce", action="store_true")
    args = parser.parse_args()
    pin = args.verify or pack(args.archive, snapshot(Path(__file__).resolve().parent, args.reproduce))
    print(encode(verify(args.archive, pin)).decode(), pin)
