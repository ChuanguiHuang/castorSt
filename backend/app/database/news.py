"""Transactional storage for CLS pages using the castor_app role."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Json, Jsonb

from backend.app.collectors.cls.client import Page
from backend.app.collectors.cls.parser import COUNTERS, fingerprint, parse_article, stable_payload


ROW_ERRORS = (ValueError, OverflowError, psycopg.DataError)


def _link(db, table, key, seen, values=None):
    """Keep the union of references. A late replay must not overwrite newer metadata."""
    values = values or {}
    row = {**key, **values, "first_seen_at": seen, "last_seen_at": seen}
    updates = [
        sql.SQL("first_seen_at = least(cur.first_seen_at, excluded.first_seen_at)"),
        sql.SQL("last_seen_at = greatest(cur.last_seen_at, excluded.last_seen_at)"),
    ]
    for name in values:
        updates.append(sql.SQL(
            "{0} = CASE WHEN excluded.last_seen_at >= cur.last_seen_at THEN excluded.{0} ELSE cur.{0} END"
        ).format(sql.Identifier(name)))
    db.execute(sql.SQL("""
        INSERT INTO news.{} AS cur ({}) VALUES ({})
        ON CONFLICT ({}) DO UPDATE SET {}
    """).format(sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, row)),
                sql.SQL(", ").join([sql.Placeholder()] * len(row)),
                sql.SQL(", ").join(map(sql.Identifier, key)), sql.SQL(", ").join(updates)),
        tuple(row.values()))


def _references(db, article, page):
    seen = page.fetched_at
    key = {"news_key": article.key}
    _link(db, "article_channels", {**key, "channel_code": page.channel}, seen)
    for ref in article.raw.get("subjects") or []:
        subject = {"subject_id": int(ref["subject_id"])}
        if subject["subject_id"] == 0:
            # Retain the label in raw_json and Parquet without conflating unrelated index tags.
            continue
        metadata = {name: ref.get(name) for name in (
            "subject_name", "subject_description", "subject_img", "category_id", "plate_id",
            "channel", "attention_num", "is_attention", "is_reporter_subject",
        )}
        _link(db, "subjects", subject, seen, {**metadata, "raw_data": Jsonb(ref)})
        _link(db, "article_subjects", {**key, **subject}, seen)
    for field in ("stock_list", "funds"):
        for ref in article.raw.get(field) or []:
            security = {**key, "source_field": field, "source_security_id": str(ref["StockID"]),
                        "relation_source": "original"}
            _link(db, "article_securities", security, seen,
                  {"security_name": ref.get("name"), "raw_data": Jsonb(ref)})


def _store(db, article, page, task_id, mode):
    # The upsert serializes writers for this key. The selected observation FK is deferred.
    oid = uuid4()
    seen = page.fetched_at
    fields = article.fields
    selected, revision, last_seen = db.execute("""
        INSERT INTO news.articles AS a
            (news_key, source, source_id, ctime, first_seen_at, last_seen_at, selected_observation_id)
        VALUES (%s, 'cls', %s, %s, %s, %s, %s)
        ON CONFLICT (news_key) DO UPDATE SET
            first_seen_at = least(a.first_seen_at, excluded.first_seen_at),
            last_seen_at = greatest(a.last_seen_at, excluded.last_seen_at)
        RETURNING selected_observation_id, coalesce(nullif(modified_time, 0), ctime), last_seen_at
    """, (article.key, fields["source_id"], fields["ctime"], seen, seen, oid)).fetchone()
    _references(db, article, page)

    promote = selected == oid
    label_changed = text_changed = False
    if not promote:
        # Compare against this channel's last observation, including changes back to a prior value.
        previous = db.execute("""
            SELECT v.payload_hash, v.raw_json FROM news.observations o
            JOIN news.versions v USING (news_key, payload_hash)
            WHERE o.news_key = %s AND o.channel_code = %s AND o.fetched_at <= %s
            ORDER BY o.fetched_at DESC, (o.payload_hash = %s) DESC, o.observation_id DESC LIMIT 1
        """, (article.key, page.channel, seen, article.payload_hash)).fetchone()
        if previous and (previous[0] == article.payload_hash or
                         fingerprint(stable_payload(previous[1])) == fingerprint(stable_payload(article.raw))):
            if seen == last_seen and article.revision_time >= revision:
                db.execute("""
                    UPDATE news.articles SET reading_num=%s, comment_num=%s, share_num=%s,
                        explain_num=%s, sort_score=%s WHERE news_key=%s
                """, (*(fields[k] for k in COUNTERS), fields["sort_score"], article.key))
            return False
        selected_at, label_hash, text_hash = db.execute("""
            SELECT o.fetched_at, v.label_hash, v.text_hash FROM news.observations o
            JOIN news.versions v USING (news_key, payload_hash)
            WHERE o.observation_id = %s
        """, (selected,)).fetchone()
        promote = (article.revision_time, seen, oid) > (revision, selected_at, selected)
        label_changed = label_hash != article.label_hash
        text_changed = text_hash != article.text_hash

    db.execute("""
        INSERT INTO news.versions
            (news_key, payload_hash, text_hash, label_hash, raw_json, source_modified_time)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (news_key, payload_hash) DO NOTHING
    """, (article.key, article.payload_hash, article.text_hash, article.label_hash,
          Json(article.raw), fields["modified_time"]))
    db.execute("""
        INSERT INTO news.observations
            (observation_id, news_key, channel_code, payload_hash, fetched_at,
             request_last_time, fetch_mode, task_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """, (oid, article.key, page.channel, article.payload_hash, seen, page.last_time, mode, task_id))
    if promote:
        current = {**fields, "selected_observation_id": oid}
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = %s").format(sql.Identifier(k)) for k in current
        )
        db.execute(sql.SQL("UPDATE news.articles SET {} WHERE news_key = %s").format(assignments),
                   (*current.values(), article.key))
    if label_changed or text_changed:
        db.execute("""
            UPDATE news.articles SET has_label_variants = has_label_variants OR %s,
                has_text_variants = has_text_variants OR %s WHERE news_key = %s
        """, (label_changed, text_changed, article.key))
    return True


@dataclass(frozen=True)
class PageResult:
    task_id: UUID
    keys: set[str]
    observations: int
    rejected: int
    status: str


def _store_row(db, raw, page, task_id, mode):
    article = parse_article(raw)
    if article.fields["ctime"] >= page.last_time:
        raise ValueError("ctime 超出请求的 last_time 边界")
    with db.transaction():
        added = _store(db, article, page, task_id, mode)
    return article, added


def retry_history_item(db, rejected_id):
    """Replay the original observation atomically, without changing the page cursor."""
    with db.transaction():
        row = db.execute("""
            SELECT r.task_id, r.channel_code, r.fetched_at, r.request_last_time,
                   r.raw_payload, r.resolved
            FROM system.rejected_items r JOIN system.crawl_tasks t USING (task_id)
            WHERE r.rejected_id=%s AND t.fetch_mode='historical' AND t.status='partial'
            FOR UPDATE OF r
        """, (rejected_id,)).fetchone()
        if not row:
            raise ValueError("找不到对应的历史单条异常")
        task, channel, fetched, cursor, payload, resolved = row
        if resolved:
            return True
        raw = json.loads(payload)
        page = Page(channel, cursor, fetched, [raw])
        try:
            _store_row(db, raw, page, task, "historical")
        except ROW_ERRORS:
            return False
        db.execute("""
            UPDATE system.rejected_items SET resolved=true, resolved_at=clock_timestamp()
            WHERE rejected_id=%s
        """, (rejected_id,))
        return True


def save_page(db, page, batch_id, mode="import"):
    """One task per sampled page. Keep malformed rows for inspection without losing their siblings."""
    keys = set()
    observations = rejected = 0
    end = datetime.fromtimestamp(page.last_time, UTC)
    start = datetime.fromtimestamp(page.last_time - 1, UTC)
    with db.transaction():
        task_id = db.execute("""
            INSERT INTO system.crawl_tasks
                (batch_id, channel_code, fetch_mode, range_start, range_end, status, started_at)
            VALUES (%s, %s, %s, %s, %s, 'running', clock_timestamp()) RETURNING task_id
        """, (batch_id, page.channel, mode, start, end)).fetchone()[0]
        for raw in page.rows:
            try:
                article, added = _store_row(db, raw, page, task_id, mode)
            except ROW_ERRORS as exc:
                db.execute("""
                    INSERT INTO system.rejected_items
                        (task_id, channel_code, fetched_at, request_last_time, raw_payload,
                         error_type, error_message)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (task_id, page.channel, page.fetched_at, page.last_time, json.dumps(raw),
                      type(exc).__name__, str(exc).replace("\x00", r"\x00")))
                rejected += 1
                continue
            start = min(start, datetime.fromtimestamp(article.fields["ctime"], UTC))
            observations += int(added)
            keys.add(article.key)

        status = "partial" if rejected else "success"
        if page.error is not None:
            status = "failed"
        db.execute("""
            UPDATE system.crawl_tasks SET range_start=%s, status=%s, page_count=%s,
                raw_count=%s, unique_count=%s, duplicate_count=%s, rejected_count=%s,
                retry_count=%s, error_message=%s, finished_at=clock_timestamp()
            WHERE task_id=%s
        """, (start, status, int(page.error is None), len(page.rows), len(keys),
              len(page.rows) - rejected - len(keys), rejected, page.retries, page.error, task_id))
    return PageResult(task_id, keys, observations, rejected, status)
