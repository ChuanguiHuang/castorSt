"""One validated daily file per dataset. No quote history is written."""
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.app.collectors.ths.client import DataError
from backend.app.collectors.ths.market import SH, encode


POOLS = ("limit_up", "limit_down")
DATASETS = (*POOLS, "dragon_tiger")


def directory(root, day):
    return Path(root) / "market" / "ths" / day.strftime("%Y/%m/%d")


def atomic_write(path, obj):
    raw = (encode(obj) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


def verified(root, day):
    folder = directory(root, day)
    path = folder / "manifest.json"
    if not path.is_file():
        return {}
    manifest = json.loads(path.read_bytes())
    if manifest.get("trade_date") != day.isoformat():
        raise DataError("归档清单日期不匹配")
    valid = {}
    for name, meta in manifest["files"].items():
        if name in DATASETS:
            item = folder / (name + ".json")
            if item.is_file() and hashlib.sha256(item.read_bytes()).hexdigest() == meta["sha256"]:
                valid[name] = meta
    return valid


def archive(client, root, day, targets=DATASETS, *, refresh=False):
    folder = directory(root, day)
    files = verified(root, day)
    errors = {}
    for name in targets:
        if name in files and not refresh:
            continue
        try:
            if name == "dragon_tiger":
                data = client.leaderboard(day)
                counts = {k: v["count"] for k, v in data["boards"].items()}
            else:
                data = client.pool(name, day)
                counts = {"total": data["total"]}
            old = files.get(name)
            if old and any(n == 0 and old["counts"].get(k) for k, n in counts.items()):
                raise DataError("空结果不能覆盖已有非空归档")
            digest = atomic_write(folder / (name + ".json"), data)
            files[name] = dict(sha256=digest, counts=counts, saved_at=datetime.now(SH).isoformat())
        except (KeyError, TypeError, ValueError, OSError) as exc:
            errors[name] = str(exc) if isinstance(exc, DataError) else type(exc).__name__
    complete = all(k in files for k in DATASETS)
    manifest = dict(trade_date=day.isoformat(), complete=complete, files=files, errors=errors)
    path = folder / "manifest.json"
    if not path.exists() or json.loads(path.read_bytes()) != manifest:
        atomic_write(path, manifest)
    return manifest
