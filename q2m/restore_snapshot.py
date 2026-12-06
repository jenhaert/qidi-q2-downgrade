"""Atomic persistent snapshots for the gated LocalHost lab, not SSH."""
import base64
import hashlib
import json
import os
import stat
from pathlib import Path

class InvalidSnapshot(RuntimeError):
    pass

class Snapshot:
    def __init__(self, host, sandbox, progress):
        self.host = host
        self.directory = Path(host.abs(sandbox))
        self.progress = progress

    def load(self):
        try:
            raw = (self.directory / "baseline.json").read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != (self.directory / "complete").read_text():
                raise ValueError("checksum mismatch")
            if digest != self.progress.data.get('snapshot'):
                raise ValueError("snapshot/journal digest mismatch")
            data = json.loads(raw)
            if data["schema"] != 2 or not data["nodes"] or not data["mcus"]:
                raise ValueError("incomplete snapshot")
            if data['binding'] != self.progress.binding:
                raise ValueError("snapshot target/run binding mismatch")
            return data
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise InvalidSnapshot("complete baseline snapshot unavailable: " + str(exc)) from exc

    def create(self, paths, services, mcus):
        if self.directory.exists() or self.progress.data.get('snapshot') is not None:
            return self.load()
        nodes = {}
        def capture(path, recurse=True):
            if path in nodes or path == "/":
                return
            target = Path(self.host.abs(path))
            if not os.path.lexists(target):
                nodes[path] = {"kind": "absent"}
            else:
                info = target.lstat()
                entry: dict = {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid,
                         "gid": info.st_gid, "atime": info.st_atime_ns, "mtime": info.st_mtime_ns}
                nodes[path] = entry
                if target.is_symlink():
                    entry.update(kind="link", target=os.readlink(target))
                    referent = target.resolve()
                    root = Path(self.host.root).resolve()
                    if referent.is_relative_to(root):
                        capture("/" + str(referent.relative_to(root)))
                    elif not (path.startswith("/etc/systemd/system/") and os.readlink(target) == "/dev/null"):
                        raise InvalidSnapshot("symlink referent outside trusted lab root: " + path)
                    # A systemd mask is a link to a device, not backup data.
                    # Record the link itself; never copy/read/restore /dev/null.
                elif target.is_dir():
                    entry["kind"] = "dir"
                    if recurse:
                        for child in sorted(target.iterdir()):
                            capture(path.rstrip("/") + "/" + child.name)
                elif target.is_file():
                    entry.update(kind="file", bytes=base64.b64encode(target.read_bytes()).decode())
                else:
                    raise InvalidSnapshot("unsupported node: " + path)
            capture(str(Path(path).parent), False)
        for path, recurse in paths:
            capture(path, recurse)
        data = {"schema": 2, "binding": self.progress.binding,
                "nodes": nodes, "services": services, "mcus": mcus}
        raw = json.dumps(data, sort_keys=True).encode()
        # Commit the expected digest BEFORE publishing anything. A partial
        # publish must never be recaptured from a possibly mutated target.
        self.progress.data['snapshot'] = hashlib.sha256(raw).hexdigest()
        self.progress.save()
        self.directory.mkdir(parents=True)
        self._publish("baseline.json", raw)
        self._publish("complete", hashlib.sha256(raw).hexdigest().encode())
        return self.load()

    def _publish(self, name, raw):
        temp = self.directory / (name + ".tmp")
        with temp.open("wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.directory / name)
        descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def restore(self, data, owned_paths, unit_names):
        nodes = data["nodes"]
        removals = set(owned_paths)
        systemd = Path(self.host.abs("/etc/systemd/system"))
        if systemd.exists():
            for path in systemd.rglob("*"):
                if path.name in unit_names:
                    removals.add("/" + str(path.relative_to(self.host.root)))
        for path in sorted(removals, key=lambda x: x.count("/"), reverse=True):
            if path not in nodes or nodes[path]["kind"] == "absent":
                target = Path(self.host.abs(path))
                if target.is_dir() and not target.is_symlink():
                    try:
                        target.rmdir()
                    except OSError:
                        pass
                else:
                    self.host.remove(path)
        for path in ("/home/mks", "/home/qidi"):
            self.host.remove(path)
        for path, node in sorted(nodes.items(), key=lambda item: item[0].count("/")):
            target = Path(self.host.abs(path))
            kind = node["kind"]
            if kind == "absent":
                continue
            if kind == "dir":
                if os.path.lexists(target) and (target.is_symlink() or not target.is_dir()):
                    self.host.remove(path)
                target.mkdir(parents=True, exist_ok=True)
            else:
                self.host.remove(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                if kind == "link":
                    os.symlink(node["target"], target)
                else:
                    self.host.write_file(path, base64.b64decode(node["bytes"]))
        for path, node in sorted(nodes.items(), key=lambda item: item[0].count("/"), reverse=True):
            target = self.host.abs(path)
            if node["kind"] == "absent":
                if os.path.isdir(target) and not os.path.islink(target):
                    try:
                        os.rmdir(target)
                    except OSError:
                        pass
                continue
            info = os.lstat(target)
            if (info.st_uid, info.st_gid) != (node["uid"], node["gid"]):
                os.chown(target, node["uid"], node["gid"], follow_symlinks=False)
            if node["kind"] != "link":
                os.chmod(target, node["mode"])
            os.utime(target, ns=(node["atime"], node["mtime"]), follow_symlinks=False)

    def verify(self, data):
        for path, node in data["nodes"].items():
            target = Path(self.host.abs(path))
            kind = node["kind"]
            if kind == "absent":
                if os.path.lexists(target) and not (target.is_dir() and any(target.iterdir())):
                    raise InvalidSnapshot("restore left new path: " + path)
                continue
            info = target.lstat()
            if (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid) != (node["mode"], node["uid"], node["gid"]):
                raise InvalidSnapshot("restore metadata mismatch: " + path)
            valid = ((kind == "link" and target.is_symlink() and os.readlink(target) == node["target"])
                     or (kind == "dir" and target.is_dir() and not target.is_symlink())
                     or (kind == "file" and not target.is_symlink() and target.is_file()
                         and target.read_bytes() == base64.b64decode(node["bytes"])))
            if not valid:
                raise InvalidSnapshot("restore bytes/type mismatch: " + path)
