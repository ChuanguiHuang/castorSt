"""Build a daily, lossless CLS snapshot from PostgreSQL."""

from collections import defaultdict
import json

import pyarrow as pa
import pyarrow.parquet as pq
from psycopg.rows import dict_row

from backend.app.collectors.cls.historical import day_bounds
from backend.app.collectors.cls.parser import COUNTERS, FLAGS, fingerprint


S, I, N, F, B = pa.string(), pa.int32(), pa.int64(), pa.float64(), pa.bool_()
TS = pa.timestamp("us", tz="Asia/Shanghai")
SUBJECTS = pa.list_(pa.struct([
    ("article_id", S), ("subject_id", N), ("subject_name", S), ("subject_img", S),
    ("subject_description", S), ("category_id", N), ("plate_id", N), ("attention_num", N),
    ("is_attention", B), ("is_reporter_subject", B), ("channel", S),
]))
SECURITIES = pa.list_(pa.struct([
    ("StockID", S), ("name", S), ("RiseRange", F), ("rise_range_has_null", F),
    ("last", F), ("status", S), ("is_stib", B), ("category", S), ("schema", S),
]))
OBSERVATIONS = pa.list_(pa.struct([
    ("observation_id", S), ("source_channel", S), ("fetched_at", TS),
    ("request_last_time", N), ("payload_hash", S), ("raw_json", S),
]))
JSON_FIELDS = (
    "author_extends", "disclaimer", "sub_titles", "tags", "plate_list", "collection",
    "comment_recommand", "images", "imgs", "audio_url", "assocCreditRating", "assocFastFact",
    "depth_extends", "invest_calendar", "timeline", "ad",
)
SCHEMA = pa.schema([
    ("id", S), ("news_key", S), ("ctime", N), ("modified_time", N),
    ("publish_date", pa.date32()), ("published_at", TS), ("modified_at", TS),
    *((k, S) for k in ("title", "brief", "content", "author", "user_id",
                       "author_extends", "disclaimer", "sub_titles")),
    ("level", S), ("type", I), ("category", S), *((k, I) for k in FLAGS),
    ("source_channels", pa.list_(S)), ("subjects", SUBJECTS), ("tags", S), ("plate_list", S),
    ("stock_list", SECURITIES), ("funds", SECURITIES), ("subject_refs_all", SUBJECTS),
    ("stock_refs_all", SECURITIES), ("fund_refs_all", SECURITIES), ("tags_all", S), ("plate_refs_all", S),
    *((k, N) for k in COUNTERS), ("collection", S), ("comment_recommand", S), ("sort_score", F),
    *((k, S) for k in ("img", "images", "imgs", "audio_url", "shareurl", "share_content",
                       "share_img", "assocArticleUrl", "assocVideoTitle", "assocVideoUrl",
                       "assocCreditRating", "assocFastFact", "depth_extends", "invest_calendar",
                       "timeline", "ad")),
    ("first_seen_at", TS), ("last_seen_at", TS), ("selected_observation_id", S),
    ("has_label_variants", B), ("has_text_variants", B), ("observations", OBSERVATIONS),
])


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _refs(raw, field):
    if raw.get(field) is None:
        return None
    rows = []
    for item in raw[field]:
        ref = item.copy()
        if field == "subjects":
            ref["subject_id"] = int(ref["subject_id"])
            if ref.get("article_id") is not None:
                ref["article_id"] = str(ref["article_id"])
        else:
            ref["StockID"] = str(ref["StockID"])
        rows.append(ref)
    return rows


def _record(article, observations, day):
    selected = None
    refs = defaultdict(dict)
    for obs in observations:
        raw = json.loads(obs["raw_json"])
        if fingerprint(raw) != obs["payload_hash"]:
            raise ValueError(f"{article['news_key']} 原始数据校验失败")
        if obs["observation_id"] == str(article["selected_observation_id"]):
            selected = raw
        for field in ("subjects", "stock_list", "funds"):
            for ref in _refs(raw, field) or []:
                key = ((ref["subject_id"], ref["subject_name"]) if field == "subjects"
                       else (ref["StockID"], ref.get("name")))
                refs[field][key] = ref
        for field in ("tags", "plate_list"):
            items = raw.get(field)
            if items is not None:
                for tag in items if isinstance(items, list) else [items]:
                    refs[field][fingerprint(tag)] = tag
    if selected is None:
        raise ValueError(f"{article['news_key']} 找不到选定的观测")
    row = {**selected, **article}
    row.update(
        id=article["source_id"], type=article["news_type"], shareurl=article["share_url"],
        publish_date=day, selected_observation_id=str(article["selected_observation_id"]),
        source_channels=sorted({obs["source_channel"] for obs in observations}),
        observations=observations, subject_refs_all=list(refs["subjects"].values()),
        stock_refs_all=list(refs["stock_list"].values()), fund_refs_all=list(refs["funds"].values()),
        tags_all=_json(list(refs["tags"].values())), plate_refs_all=_json(list(refs["plate_list"].values())),
    )
    for field in JSON_FIELDS:
        row[field] = _json(selected[field]) if field in selected else None
    for field in ("subjects", "stock_list", "funds"):
        row[field] = _refs(selected, field)
    return row


def daily_table(db, day):
    bounds = day_bounds(day)
    observations = defaultdict(list)
    with db.cursor(row_factory=dict_row) as cur:
        cur.execute("""
            SELECT o.news_key, o.observation_id::text, o.channel_code AS source_channel,
                   o.fetched_at, o.request_last_time, o.payload_hash, v.raw_json::text
            FROM news.articles a JOIN news.observations o USING (news_key)
            JOIN news.versions v USING (news_key, payload_hash)
            WHERE a.source='cls' AND a.published_at >= to_timestamp(%s)
              AND a.published_at < to_timestamp(%s)
            ORDER BY o.news_key, o.fetched_at, o.observation_id
        """, bounds)
        for obs in cur:
            observations[obs.pop("news_key")].append(obs)
        cur.execute("""
            SELECT * FROM news.articles WHERE source='cls'
            AND published_at >= to_timestamp(%s) AND published_at < to_timestamp(%s)
            ORDER BY published_at, news_key
        """, bounds)
        records = [_record(a, observations[a["news_key"]], day) for a in cur]
    return pa.Table.from_pylist(records, schema=SCHEMA)


def write_checked(table, path):
    if not table.num_rows or table.schema != SCHEMA:
        raise ValueError("空表或归档列定义不匹配")
    pq.write_table(table, path, compression="zstd")
    if not pq.ParquetFile(path).read().equals(table):
        raise ValueError("Parquet 回读与数据库快照不一致")
