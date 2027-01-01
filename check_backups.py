"""Offline inventory and comparison against a separately retained baseline."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path

from storage import META_LIMIT, Store, metadata_target


def inventory(folder, include_metadata=False):
    store = Store(folder)
    try:
        fcntl.flock(store.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        records = []
        archives = {}
        references = {}
        problems = []
        for name, before in sorted(store.listing()):
            if not include_metadata and not name.endswith(b".tar"):
                continue
            with store.reader(name) as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                after = os.fstat(stream.fileno())
                if name.endswith(b".tar"):
                    archives[name] = after.st_size
                else:
                    stream.seek(0)
                    try:
                        target, size = metadata_target(name, stream.read(META_LIMIT + 1))
                        if target in references:
                            problems.append(os.fsdecode(name))
                        references[target] = size
                    except (ValueError, PermissionError):
                        problems.append(os.fsdecode(name))
            if any((s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) !=
                   (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                   for s in (after, store.stat(name))):
                raise RuntimeError(f"File changed during scan: {name!r}")
            records.append({"name": os.fsdecode(name), "size": after.st_size, "sha256": digest})
        fs = os.fstatvfs(store.fd)
        if include_metadata:
            problems.extend(os.fsdecode(n) for n in archives.keys() | references.keys()
                            if archives.get(n) != references.get(n))
        return {"free_bytes": fs.f_bavail * fs.f_frsize, "files": records,
                "invalid_pairs": sorted(problems)}
    finally:
        store.close()


def verify(current, saved):
    actual = {r["name"]: r for r in current["files"]}
    expected = {r["name"]: r for r in saved["files"]}
    if not any(n.endswith(".tar") for n in expected):
        raise ValueError("No archives in baseline")
    return sorted(set(current["invalid_pairs"]) |
                  {n for n, r in expected.items() if actual.get(n) != r})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    result = inventory(args.folder, include_metadata=True)
    if args.verify:
        failures = verify(result, json.loads(args.verify.read_text()))
        print(json.dumps({"missing_or_changed": failures}))
        raise SystemExit(int(bool(failures)))
    if result["invalid_pairs"]:
        print(json.dumps({"invalid_pairs": result["invalid_pairs"]}))
        raise SystemExit(1)
    if args.save:
        if not result["files"]:
            parser.error("No backups to record")
        with args.save.open("x") as output:
            json.dump(result, output, indent=2)
    else:
        print(json.dumps(result, indent=2))
