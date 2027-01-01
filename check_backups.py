import argparse
import hashlib
import json
import shutil
from pathlib import Path

def inventory(folder):
    records = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != ".tar":
            continue
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            before = path.stat()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise RuntimeError(f"File changed during scan: {path.name}")
        records.append({"name": path.name, "size": after.st_size, "sha256": digest.hexdigest()})
    return {"free_bytes": shutil.disk_usage(folder).free, "files": records}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(inventory(args.folder), indent=2))
