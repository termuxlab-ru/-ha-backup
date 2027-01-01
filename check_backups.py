"""Offline inventory and comparison against a separately retained baseline."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from storage import META_LIMIT, NAME, STAGING, Store, metadata_target


def inventory(folder, include_metadata=False):
    store = Store(folder, recover=False)
    try:
        fcntl.flock(store.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        pending = set(os.listdir(store.fd)).intersection((*STAGING, ".pair"))
        if pending:
            raise RuntimeError("Unfinished upload. Files left untouched: " +
                               ", ".join(sorted(pending)))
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
    if (not isinstance(saved, dict) or not isinstance(saved.get("files"), list)
            or not saved["files"] or saved.get("invalid_pairs")):
        raise ValueError("Invalid or empty baseline")
    expected = {}
    for record in saved["files"]:
        if not isinstance(record, dict):
            raise ValueError("Invalid baseline record")
        name = record.get("name")
        digest = record.get("sha256")
        if (not isinstance(name, str) or not NAME.fullmatch(os.fsencode(name))
                or name in expected or type(record.get("size")) is not int
                or record["size"] <= 0 or not isinstance(digest, str)
                or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("Invalid or duplicate baseline record")
        expected[name] = record
    if sum(name.endswith(".tar") for name in expected) * 2 != len(expected):
        raise ValueError("Incomplete baseline: archive and metadata counts differ")
    return sorted(set(current["invalid_pairs"]) |
                  {n for n, r in expected.items() if actual.get(n) != r})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.save and args.save.resolve().is_relative_to(args.folder.resolve()):
        parser.error("Save the baseline outside the backup directory")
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
        with os.fdopen(os.open(args.save, os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                               0o600), "w") as output:
            json.dump(result, output, indent=2)
    else:
        print(json.dumps(result, indent=2))

if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        print("Storage busy. Retry when the transfer finishes.", file=sys.stderr)
        raise SystemExit(2)
    except (OSError, RuntimeError, ValueError, RecursionError) as error:
        print(f"Check failed: {error}", file=sys.stderr)
        raise SystemExit(2)
