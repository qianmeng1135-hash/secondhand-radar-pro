"""Check Windows build wheels, optionally fetching exact locked files from PyPI.

This command does not install packages or run downloaded code. Paths are relative
to this repository, so a verified wheelhouse can be copied to an offline PC.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ("windows-py311", "windows-imaging")
MAX_BYTES = 32 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url, limit):
    with build_opener(NoRedirect).open(url, timeout=45) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("unexpected response")
        payload = response.read(limit + 1)
        if not payload or len(payload) > limit:
            raise ValueError("missing or oversized file")
        return payload


def fetch(name, digest, read=download):
    distribution, version = name.split("-")[:2]
    index = f"https://pypi.org/pypi/{distribution}/{version}/json"
    records = json.loads(read(index, 8 * 1024 * 1024))["urls"]
    matches = [r for r in records if r["filename"] == name and not r.get("yanked")]
    if len(matches) != 1 or matches[0]["digests"]["sha256"] != digest:
        raise ValueError("PyPI metadata differs from the lock file: " + name)
    record = matches[0]
    url = urlsplit(record["url"])
    if (url.scheme != "https" or url.netloc != "files.pythonhosted.org" or url.query or
            url.fragment or not url.path.startswith("/packages/") or not url.path.endswith("/" + name)):
        raise ValueError("unexpected PyPI file URL")
    size = record["size"]
    if not isinstance(size, int) or not 0 < size <= MAX_BYTES:
        raise ValueError("invalid wheel size")
    payload = read(record["url"], size)
    if len(payload) != size or hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("download failed SHA-256 verification: " + name)
    return payload


def prepare(folder, allow_download, retrieve=fetch):
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("wheelhouse must be a local directory")
    manifest = json.loads((folder / "SHA256SUMS.json").read_text(encoding="utf-8"))
    extra = {p.name for p in folder.glob("*.whl")} - set(manifest)
    if extra:
        raise ValueError("unexpected wheels in " + folder.name)
    for name, digest in sorted(manifest.items()):
        if not re.fullmatch(r"[\w.]+-[0-9.]+-[\w.]+-[\w.]+-[\w.]+\.whl", name, re.ASCII):
            raise ValueError("invalid wheel name")
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("invalid SHA-256 manifest")
        target = folder / name
        if target.is_symlink():
            raise ValueError("refusing symbolic link: " + name)
        if not target.exists():
            if not allow_download:
                raise ValueError("missing " + name + " (use --download or copy a verified wheelhouse)")
            with TemporaryDirectory(dir=folder) as temp:
                staged = Path(temp) / name
                staged.write_bytes(retrieve(name, digest))
                if hashlib.sha256(staged.read_bytes()).hexdigest() != digest:
                    raise ValueError("invalid staged wheel: " + name)
                staged.replace(target)
        if target.stat().st_size > MAX_BYTES or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("existing file failed verification, not overwritten: " + name)
        print("OK", name)
    return len(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="fetch missing locked wheels from PyPI")
    args = parser.parse_args()
    try:
        count = sum(prepare(ROOT / "wheelhouse" / d, args.download) for d in DIRECTORIES)
        if count != 8:
            raise ValueError("expected 8 build inputs")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("Windows dependencies not ready:", exc, file=sys.stderr)
        return 1
    print("Verified", count, "Windows wheels. No packages installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
