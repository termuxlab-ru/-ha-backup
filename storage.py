"""Small SFTP v3 subsystem for OpenSSH. Only one virtual directory."""
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import stat
import struct
import sys

QUOTA = 4 * 1024**3
RESERVE = 256 * 1024**2
MAX_FILES = 1024
META_LIMIT = 1024**2
ROOT = b"/backup"
STAGING = (".incoming", ".publishing", ".metadata", ".ready", ".intent")
NAME = re.compile(rb"(?:[^./\\\x00-\x1f][^/\\\x00-\x1f]*\.tar|\.[\w-]+\.metadata\.json)")


def u32(i):
    return struct.pack(">I", i)


def string(data):
    return u32(len(data)) + data


def status(code):
    return b"e" + u32(code) + string(b"") * 2


class Packet:
    def __init__(self, data):
        self.data = data

    def take(self, n):
        if len(self.data) < n:
            raise ValueError
        value, self.data = self.data[:n], self.data[n:]
        return value

    def number(self, n=4):
        return int.from_bytes(self.take(n), "big")

    def string(self):
        return self.take(self.number())


def filename(path):
    name = path.removeprefix(ROOT + b"/")
    if len(name) > 255 or not NAME.fullmatch(name):
        raise PermissionError
    return name


def attrs(st):
    return u32(5) + struct.pack(">QI", st.st_size, st.st_mode)


def entry(name, st):
    return string(name) * 2 + attrs(st)


def regular(st):
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise PermissionError
    return st


def metadata_target(name, raw):
    try:
        if len(raw) > META_LIMIT:
            raise ValueError
        doc = json.loads(raw.decode("utf-8"))
        path = doc["file_path"].encode()
        target = filename(path)
        fields = doc["metadata"]
        required = {"addons": list, "backup_id": str, "date": str,
                    "database_included": bool, "extra_metadata": dict,
                    "folders": list, "homeassistant_included": bool,
                    "name": str, "protected": bool, "size": int}
        if (not isinstance(fields, dict) or "homeassistant_version" not in fields
                or any(type(fields.get(k)) is not t for k, t in required.items())
                or not target.endswith(b".tar") or path != ROOT + b"/" + target
                or name != b"." + fields["backup_id"].encode() + b".metadata.json"
                or fields["size"] <= 0):
            raise ValueError
        return target, fields["size"]
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as err:
        raise ValueError("Invalid HA metadata") from err


class Store:
    def __init__(self, folder, *, recover=True):
        self.fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        self.handles = {}
        self.counter = 0
        self.pending = None
        if not recover:
            return
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            cleanup(self.fd)
        except Exception:
            os.close(self.fd)
            raise
        else:
            fcntl.flock(self.fd, fcntl.LOCK_UN)

    def stat(self, name):
        return regular(os.stat(name, dir_fd=self.fd, follow_symlinks=False))

    def reader(self, name):
        self.stat(name)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=self.fd)
        stream = os.fdopen(fd, "rb")
        try:
            regular(os.fstat(fd))
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except Exception:
            stream.close()
            raise
        return stream

    def listing(self):
        result = []
        for item in os.listdir(self.fd):
            name = os.fsencode(item)
            if NAME.fullmatch(name):
                try:
                    result.append((name, self.stat(name)))
                except (PermissionError, FileNotFoundError):
                    continue
        return result

    def handle(self, obj):
        self.counter += 1
        key = u32(self.counter)
        self.handles[key] = obj
        return b"f" + string(key)

    def request(self, op, p):
        if op in (3, 7, 11, 13, 16, 17):
            path = p.string()
            directory = path in (b"", b".", b"/", ROOT, ROOT+b"/", ROOT+b"/.")
            if directory:
                st = os.fstat(self.fd)
                if op == 16:
                    return b"h" + u32(1) + entry(ROOT, st)
                if op in (7, 17):
                    return b"i" + attrs(st)
                if op == 11 and len(self.handles) < 16:
                    return self.handle(self.listing())
                raise PermissionError
            name = filename(path)
            if op in (7, 17):
                return b"i" + attrs(self.stat(name))
            if op == 16:
                return b"h" + u32(1) + entry(ROOT+b"/"+name, self.stat(name))
            if op == 13:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    cleanup(self.fd)
                    with self.reader(name) as stream:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        os.unlink(name, dir_fd=self.fd)
                        os.fsync(self.fd)
                finally:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
                return status(0)
            if len(self.handles) >= 16:
                raise PermissionError
            flags = p.number()
            if flags == 1:
                return self.handle(self.reader(name))
            if flags in (26, 42, 58):
                if name.endswith(b".json"):
                    if self.pending is None:
                        raise PermissionError
                    upload = self.pending
                    self.pending = None
                    try:
                        upload.begin_metadata(name)
                    except Exception:
                        upload.close()
                        raise
                    return self.handle(upload)
                return self.handle(Upload(self, name))
            raise PermissionError

        if op not in (4, 5, 6, 8, 12):
            return status(8)
        key = p.string()
        obj = self.handles[key]
        if op == 4:
            del self.handles[key]
            if isinstance(obj, Upload):
                if obj.meta is None:
                    try:
                        obj.finish_archive()
                    except Exception:
                        obj.close()
                        raise
                    self.pending = obj
                else:
                    obj.commit()
            elif not isinstance(obj, list):
                obj.close()
            return status(0)
        if isinstance(obj, list):
            if op != 12:
                raise PermissionError
            batch = obj[:64]
            del obj[:64]
            return (b"h" + u32(len(batch)) + b"".join(entry(*x) for x in batch)
                    if batch else status(1))
        if isinstance(obj, Upload):
            if op == 6:
                obj.write(p)
                return status(0)
            raise PermissionError
        if op == 8:
            return b"i" + attrs(os.fstat(obj.fileno()))
        if op == 5:
            obj.seek(p.number(8))
            data = obj.read(min(p.number(), 65536))
            return b"g" + string(data) if data else status(1)
        raise PermissionError

    def close(self):
        if self.pending is not None:
            self.pending.close()
        for obj in self.handles.values():
            if not isinstance(obj, list):
                obj.close()
        os.close(self.fd)


def absent(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    return False


def publish(fd, source, target):
    # All mutations are serialized by the directory lock. This directory
    # must be private to the service, including during crash recovery.
    if not absent(fd, target):
        raise FileExistsError(target)
    os.rename(source, target, src_dir_fd=fd, dst_dir_fd=fd)


def recover_pair(fd):
    """Undo an interrupted first rename only if the staged inode matches."""
    if absent(fd, ".pair"):
        return
    if not absent(fd, ".metadata") and absent(fd, ".ready"):
        handle = os.open(".pair", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as journal:
            regular(os.fstat(handle))
            record = json.loads(journal.read(4096))
        name = filename(record["name"].encode())
        if not name.endswith(b".tar"):
            raise ValueError("Invalid publication record")
        if not absent(fd, name):
            st = regular(os.stat(name, dir_fd=fd, follow_symlinks=False))
            if (st.st_dev, st.st_ino) != (record["dev"], record["ino"]):
                raise FileExistsError("Publication destination changed")
            publish(fd, name, ".ready")
            os.fsync(fd)
    os.unlink(".pair", dir_fd=fd)
    os.fsync(fd)


def cleanup(fd):
    """Recover a rename transaction or a legacy hard-link publication."""
    recover_pair(fd)
    try:
        staged = os.stat(".publishing", dir_fd=fd, follow_symlinks=False)
        meta = os.stat(".metadata", dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        # The staging links survive until both final links have been synced.
        # Remove only a newly linked, unpaired name of exactly the staged inode.
        if (stat.S_ISREG(staged.st_mode) and stat.S_ISREG(meta.st_mode)
                and sorted((staged.st_nlink, meta.st_nlink)) == [1, 2]):
            partial = staged if staged.st_nlink == 2 else meta
            suffix = b".tar" if partial is staged else b".metadata.json"
            for item in os.listdir(fd):
                name = os.fsencode(item)
                if not name.endswith(suffix) or not NAME.fullmatch(name):
                    continue
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if os.path.samestat(current, partial):
                    os.unlink(name, dir_fd=fd)
                    os.fsync(fd)
                    break
    for temp in STAGING:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


class Upload:
    """One writer across sessions. Publish exclusively on successful CLOSE."""
    def __init__(self, store, name):
        self.name = name
        self.meta = None
        self.fd = os.open(".", os.O_DIRECTORY, dir_fd=store.fd)
        self.failed = False
        self.stream = None
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cleanup(self.fd)
            items = store.listing()
            if len(items) + 2 > MAX_FILES or any(n == name for n, _ in items):
                raise PermissionError
            self.limit = QUOTA - sum(st.st_size for _, st in items)
            self.remaining = self.limit
            self.stream = self.create(".incoming")
        except Exception:
            os.close(self.fd)
            raise

    def create(self, temp):
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=self.fd)
        return os.fdopen(fd, "w+b", buffering=0)

    def finish_archive(self):
        if self.failed or not self.stream.tell():
            raise PermissionError
        self.size = self.stream.tell()
        os.fsync(self.stream.fileno())
        self.stream.close()

    def begin_metadata(self, name):
        self.meta = name
        self.limit = min(META_LIMIT, self.remaining - self.size)
        self.stream = self.create(".metadata")

    def write(self, packet):
        if self.failed:
            raise PermissionError
        self.failed = True
        offset, data = packet.number(8), packet.string()
        fs = os.fstatvfs(self.fd)
        if (offset != self.stream.tell() or offset + len(data) > self.limit
                or fs.f_bavail * fs.f_frsize < RESERVE + len(data)):
            raise PermissionError
        if self.stream.write(data) != len(data):
            raise OSError
        self.failed = False

    def commit(self):
        try:
            if self.failed or self.meta is None:
                raise PermissionError
            self.stream.seek(0)
            if metadata_target(self.meta, self.stream.read()) != (self.name, self.size):
                raise ValueError("Archive name or size mismatch")
            os.fsync(self.stream.fileno())
            for target in (self.name, self.meta):
                if not absent(self.fd, target):
                    raise FileExistsError(target)
            publish(self.fd, ".incoming", ".ready")
            st = regular(os.stat(".ready", dir_fd=self.fd, follow_symlinks=False))
            with self.create(".intent") as journal:
                record = json.dumps({"name": self.name.decode(), "dev": st.st_dev,
                                     "ino": st.st_ino}).encode()
                if journal.write(record) != len(record):
                    raise OSError("Short journal write")
                os.fsync(journal.fileno())
            publish(self.fd, ".intent", ".pair")
            os.fsync(self.fd)
            publish(self.fd, ".ready", self.name)
            os.fsync(self.fd)
            publish(self.fd, ".metadata", self.meta)
            os.fsync(self.fd)
            os.unlink(".pair", dir_fd=self.fd)
            os.fsync(self.fd)
        finally:
            self.close()

    def close(self):
        try:
            self.stream.close()
            cleanup(self.fd)
        finally:
            os.close(self.fd)


def serve(store, source, sink):
    initialized = False
    while True:
        signal.alarm(120)
        header = source.read(4)
        if not header:
            return
        size = int.from_bytes(header, "big")
        if len(header) != 4 or not 5 <= size <= 1024**2:
            return
        data = source.read(size)
        if len(data) != size:
            return
        op, key = data[0], data[1:5]
        if not initialized:
            if op != 1 or key < u32(3):
                return
            response = b"\x02" + u32(3)
            initialized = True
        else:
            try:
                reply = store.request(op, Packet(data[5:]))
            except FileNotFoundError:
                reply = status(2)
            except PermissionError:
                print("SFTP operation denied", op, file=sys.stderr)
                reply = status(3)
            except (OSError, KeyError, ValueError, OverflowError):
                print("SFTP operation failed", op, file=sys.stderr)
                reply = status(4)
            response = reply[:1] + key + reply[1:]
        sink.write(string(response))
        sink.flush()


if __name__ == "__main__":
    store = Store(Path(__file__).parent / "storage")
    try:
        serve(store, sys.stdin.buffer, sys.stdout.buffer)
    finally:
        store.close()
