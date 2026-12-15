"""Normalize searchable columns without modifying the original CLS objects."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import math


TEXT = ("title", "brief", "content", "sub_titles")
FLAGS = (
    "bold", "recommend", "jpush", "confirmed", "is_top",
    "in_roll", "is_ad", "is_fad", "has_img", "status", "deny_comment", "gray_share",
)
LABELS = (
    "level", "type", "category", *FLAGS,
    "subjects", "tags", "plate_list", "stock_list", "funds",
)
COUNTERS = ("reading_num", "comment_num", "share_num", "explain_num")
ACTIVITY = {*COUNTERS, "collection", "comment_recommand", "sort_score"}
QUOTES = {"RiseRange", "rise_range_has_null", "last"}
VOLATILE = {"subjects": {"attention_num", "is_attention"}, "stock_list": QUOTES, "funds": QUOTES}


def fingerprint(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def stable_payload(raw):
    """Ignore changing counters and quotes only for revision detection."""
    result = {k: v for k, v in raw.items() if k not in ACTIVITY}
    for name, ignored in VOLATILE.items():
        if isinstance(raw.get(name), list):
            result[name] = [{k: v for k, v in ref.items() if k not in ignored} for ref in raw[name]]
    return result


def identifier(value, field):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and "\x00" not in value and value.strip() not in ("", "0"):
        return value
    raise ValueError(f"{field} 缺少有效标识")


def timestamp(value, field):
    if type(value) is str and value.isdecimal():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} 需要正整数秒时间戳")
    try:
        datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError(f"{field} 超出时间范围") from exc
    return value


def _validate_refs(raw):
    for name in VOLATILE:
        refs = raw.get(name)
        if refs is None:
            continue
        if not isinstance(refs, list) or not all(isinstance(r, dict) for r in refs):
            raise ValueError(f"{name} 需要对象列表")
        for ref in refs:
            if name == "subjects":
                # Some named index tags carry the placeholder 0 and no canonical subject.
                subject_id = ref.get("subject_id")
                if type(subject_id) not in (int, str) or not str(subject_id).isdecimal():
                    raise ValueError("subject_id 需要数字")
                if not isinstance(ref.get("subject_name"), str):
                    raise ValueError("缺少 subject_name")
                for key in ("category_id", "plate_id", "attention_num"):
                    if ref.get(key) is not None and type(ref[key]) is not int:
                        raise ValueError(f"subjects.{key} 需要整数")
                for key in ("is_attention", "is_reporter_subject"):
                    if ref.get(key) is not None and not isinstance(ref[key], bool):
                        raise ValueError(f"subjects.{key} 需要布尔值")
                text_fields = ("subject_description", "subject_img", "channel")
            else:
                identifier(ref.get("StockID"), f"{name}.StockID")
                text_fields = ("name",)
            for key in text_fields:
                if ref.get(key) is not None and not isinstance(ref[key], str):
                    raise ValueError(f"{name}.{key} 需要文本")


@dataclass(frozen=True)
class Article:
    raw: dict
    fields: dict
    payload_hash: str
    text_hash: str
    label_hash: str

    @property
    def key(self):
        return "cls:" + self.fields["source_id"]

    @property
    def revision_time(self):
        return self.fields["modified_time"] or self.fields["ctime"]


def parse_article(raw):
    if not isinstance(raw, dict):
        raise ValueError("电报必须是 JSON 对象")
    fields = {
        "source_id": identifier(raw.get("id"), "id"),
        "ctime": timestamp(raw.get("ctime"), "ctime"),
    }
    modified = raw.get("modified_time")
    if modified is not None:
        modified = 0 if modified in (0, "0") else timestamp(modified, "modified_time")
    fields["modified_time"] = modified
    for name in ("title", "brief", "content", "author", "level", "category", "shareurl"):
        value = raw.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} 需要文本")
        # PostgreSQL text cannot contain NUL. Keep raw and all hashes source-faithful.
        fields["share_url" if name == "shareurl" else name] = (
            value.replace("\x00", "") if value is not None else None
        )
    user = raw.get("user_id")
    if user is not None and type(user) not in (int, str):
        raise ValueError("user_id 格式异常")
    fields["user_id"] = str(user) if user is not None else None
    for name in ("type", *FLAGS, *COUNTERS):
        value = raw.get(name)
        if value is not None and type(value) is not int:
            raise ValueError(f"{name} 需要整数")
        fields["news_type" if name == "type" else name] = value
    score = raw.get("sort_score")
    if score is not None and (type(score) not in (float, int) or not math.isfinite(score)):
        raise ValueError("sort_score 格式异常")
    fields["sort_score"] = score

    _validate_refs(raw)
    stable = stable_payload(raw)
    return Article(raw, fields, fingerprint(raw),
                   fingerprint({k: stable[k] for k in TEXT if k in stable}),
                   fingerprint({k: stable[k] for k in LABELS if k in stable}))
