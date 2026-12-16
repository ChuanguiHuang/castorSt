"""One validated daily file per dataset. No quote history is written."""
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.collectors.ths.client import BOARDS, DataError, board_counts
from backend.app.collectors.ths.market import SH, encode


POOLS = ("limit_up", "limit_down")
BOARD_FILES = {"dragon_tiger_" + kind: kind for kind in BOARDS}
DATASETS = (*POOLS, *BOARD_FILES)
READABLE = (*DATASETS, "dragon_tiger")


def directory(root, day):
    return Path(root) / "market" / "ths" / day.strftime("%Y/%m/%d")


def atomic_write(path, obj):
    raw = obj if isinstance(obj, bytes) else (encode(obj) + "\n").encode()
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


def validate_pool(data, day):
    if not isinstance(data, dict) or data.get("trade_date") != day.isoformat():
        raise DataError("股票池交易日不匹配")
    rows = data.get("item")
    if (not isinstance(rows, list) or len(rows) != data.get("total")
            or not all(isinstance(r, dict) and isinstance(r.get("thscode"), str) and r["thscode"] for r in rows)
            or len({r["thscode"] for r in rows}) != len(rows)):
        raise DataError("股票池数量或代码无效")
    return data


def pool_bytes(data, day, kind):
    rows = validate_pool(data, day)["item"]
    # Stable column types even for empty pools or a day with no open_times.
    fields = dict(thscode=pa.string(), ticker=pa.string(), name=pa.string(),
                  last_price=pa.float64(), price_change_ratio_pct=pa.float64())
    if kind == "limit_up":
        fields.update(is_st=pa.bool_(), is_new=pa.bool_(), limit_up_time=pa.string(),
                      limit_up_reason=pa.string(), continue_day_text=pa.string(),
                      continue_day_cnt=pa.int64(), seal_money=pa.float64(),
                      max_seal_money=pa.float64(), open_times=pa.int64())
    else:
        fields.update(first_limit_time=pa.string(), last_limit_time=pa.string(), turnover_ratio_pct=pa.float64())
    keys = dict.fromkeys(k for row in rows for k in row) or fields
    columns = {k: pa.array([row.get(k) for row in rows], type=fields.get(k)) for k in keys}
    meta = {k: v for k, v in data.items() if k != "item"}
    table = pa.table(columns).replace_schema_metadata({b"pool": encode(meta).encode(), b"kind": kind.encode()})
    out = pa.BufferOutputStream()
    pq.write_table(table, out, compression="zstd", write_statistics=False)
    return out.getvalue().to_pybytes()


def archive_path(root, day, kind, meta):
    if kind not in READABLE or meta.get("format", "json") not in ("json", "parquet"):
        raise DataError("归档格式无效")
    return directory(root, day) / (kind + "." + meta.get("format", "json"))


def read_pool(root, day, kind, meta):
    raw = archive_path(root, day, kind, meta).read_bytes()
    if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise DataError("股票池校验失败")
    if meta.get("format") == "parquet":
        table = pq.ParquetFile(pa.BufferReader(raw)).read()
        info = table.schema.metadata or {}
        if info.get(b"kind") != kind.encode():
            raise DataError("股票池类型不匹配")
        data = dict(json.loads(info[b"pool"]), item=table.to_pylist())
    else:
        data = json.loads(raw)
    validate_pool(data, day)
    if data["total"] != meta["counts"]["total"]:
        raise DataError("股票池与清单数量不一致")
    return data


def manifest_files(root, day):
    folder = directory(root, day)
    path = folder / "manifest.json"
    if not path.is_file():
        return {}
    manifest = json.loads(path.read_bytes())
    if (not isinstance(manifest, dict) or manifest.get("trade_date") != day.isoformat()
            or not isinstance(manifest.get("files"), dict)):
        raise DataError("归档清单日期不匹配")
    return manifest["files"]


def verified(root, day):
    valid = {}
    for name, meta in manifest_files(root, day).items():
        if name in READABLE:
            item = archive_path(root, day, name, meta)
            if item.is_file() and hashlib.sha256(item.read_bytes()).hexdigest() == meta["sha256"]:
                valid[name] = meta
    return valid


def _board(client, day, kind, legacy):
    # Reuse verified historical bundles without changing the original file.
    if legacy is not None:
        try:
            bundle = json.loads(legacy.read_bytes())
            data = bundle["boards"][kind]
            counts = board_counts(data, kind, day)
            return dict(data, received_at=bundle["received_at"]), counts
        except (KeyError, TypeError, ValueError, OSError):
            pass
    data, counts = client.board(kind, day)
    return dict(data, received_at=datetime.now(SH).isoformat()), counts


def archive(client, root, day, targets=DATASETS, *, refresh=False):
    folder = directory(root, day)
    files = verified(root, day)
    legacy = folder / "dragon_tiger.json" if "dragon_tiger" in files and not refresh else None
    errors = {}
    for name in targets:
        if name in files and not refresh:
            continue
        try:
            if name in BOARD_FILES:
                data, counts = _board(client, day, BOARD_FILES[name], legacy)
            else:
                data = client.pool(name, day)
                counts = {"total": data["total"]}
            old = files.get(name)
            if old and any(n == 0 and old["counts"].get(k) for k, n in counts.items()):
                raise DataError("空结果不能覆盖已有非空归档")
            fmt = "parquet" if name in POOLS else "json"
            payload = pool_bytes(data, day, name) if name in POOLS else data
            digest = atomic_write(folder / (name + "." + fmt), payload)
            files[name] = dict(sha256=digest, counts=counts, saved_at=datetime.now(SH).isoformat(), format=fmt)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            errors[name] = str(exc) if isinstance(exc, DataError) else type(exc).__name__
    complete = all(k in files for k in DATASETS)
    manifest = dict(trade_date=day.isoformat(), complete=complete, files=files, errors=errors)
    path = folder / "manifest.json"
    if not path.exists() or json.loads(path.read_bytes()) != manifest:
        atomic_write(path, manifest)
    return manifest
