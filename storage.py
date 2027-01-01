"""Small SFTP v3 subsystem for OpenSSH. Only one virtual directory."""
import fcntl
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
ROOT = b"/backup"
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


class Store:
    def __init__(self, folder):
        self.fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        self.handles = {}
        self.counter = 0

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
                with self.reader(name) as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    os.unlink(name, dir_fd=self.fd)
                return status(0)
            if len(self.handles) >= 16:
                raise PermissionError
            flags = p.number()
            if flags == 1:
                return self.handle(self.reader(name))
            if flags in (26, 42, 58):
                return self.handle(Upload(self, name))
            raise PermissionError

        if op not in (4, 5, 6, 8, 12):
            return status(8)
        key = p.string()
        obj = self.handles[key]
        if op == 4:
            del self.handles[key]
            if isinstance(obj, Upload):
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
        for obj in self.handles.values():
            if not isinstance(obj, list):
                obj.close()
        os.close(self.fd)


class Upload:
    """One writer across sessions. Publish exclusively on successful CLOSE."""
    def __init__(self, store, name):
        self.name = name
        self.fd = os.open(".", os.O_DIRECTORY, dir_fd=store.fd)
        self.failed = False
        self.stream = None
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            items = store.listing()
            if len(items) >= MAX_FILES or any(n == name for n, _ in items):
                raise PermissionError
            self.limit = QUOTA - sum(st.st_size for _, st in items)
            if name.endswith(b".json"):
                self.limit = min(self.limit, 1024**2)
            self.cleanup()
            fd = os.open(".incoming", os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                         0o600, dir_fd=self.fd)
            self.stream = os.fdopen(fd, "wb", buffering=0)
        except Exception:
            os.close(self.fd)
            raise

    def cleanup(self):
        try:
            os.unlink(".incoming", dir_fd=self.fd)
        except FileNotFoundError:
            pass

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
            if self.failed or not self.stream.tell():
                raise PermissionError
            os.fsync(self.stream.fileno())
            os.link(".incoming", self.name, src_dir_fd=self.fd,
                    dst_dir_fd=self.fd, follow_symlinks=False)
        finally:
            self.close()

    def close(self):
        try:
            self.stream.close()
            self.cleanup()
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
