"""Shared index for archived and live CLS reader entries."""
from calendar import monthrange
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import re
from typing import Literal

import pyarrow.parquet as pq
from pydantic import BaseModel

from backend.app.core.config import data_root


Channel = Literal["all", "red", "announcement", "watch", "hk_us", "fund", "remind"]
Order = Literal["featured", "newest", "oldest"]
COLUMNS = [
    "id", "published_at", "level", "title", "content", "source_channels",
    "subject_refs_all", "stock_refs_all",
]

JANUARY = "2026-01"
JANUARY_DAYS = range(1, monthrange(2026, 1)[1] + 1)
PREVIEW_MONTH = "2026-02"
# Match weekdays across the month boundary without writing simulated data to Parquet.
PREVIEW_DAYS = {25: 1, 26: 2, 27: 3}


class CalendarMonth(BaseModel):
    month: str
    days: list[int]
    sample: bool = False


CALENDAR = [
    CalendarMonth(month=JANUARY, days=list(JANUARY_DAYS)),
    CalendarMonth(month=PREVIEW_MONTH, days=list(PREVIEW_DAYS.values()), sample=True),
]


class Reference(BaseModel):
    id: str
    name: str


class Headline(BaseModel):
    id: str
    month: str
    day: int
    sample_source: date | None = None
    time: str
    level: str
    title: str
    preview: str
    channels: list[str]
    topic: str | None


class Article(Headline):
    body: str
    subjects: list[Reference]
    stocks: list[Reference]


class Detail(BaseModel):
    article: Article
    related: list[Headline]


class NewsPage(BaseModel):
    items: list[Headline]
    total: int
    offset: int
    counts: dict[str, int]


class Options(BaseModel):
    subjects: list[Reference]
    stocks: list[Reference]


@dataclass
class Entry:
    article: Article
    search: str
    links: set[tuple[str, str]]


def make_entry(row):
    title = (row["title"] or "").strip()
    text = row["content"].strip()
    body = text.removeprefix(f"【{title}】").strip() if title else text
    subjects = [Reference(id=str(s["subject_id"]), name=s["subject_name"])
                for s in row["subject_refs_all"] or []]
    stocks = [Reference(id=s["StockID"], name=s["name"] or s["StockID"])
              for s in row["stock_refs_all"] or []]
    published = row["published_at"]
    article = Article(
        id=row["id"], month=published.strftime("%Y-%m"), day=published.day,
        time=published.strftime("%H:%M:%S"),
        title=title, body=body, preview="" if title else body[:120],
        channels=row["source_channels"], level=row["level"],
        topic=subjects[0].name if subjects else None, subjects=subjects, stocks=stocks,
    )
    search = " ".join([text, title, *(s.name for s in subjects),
                       *(f"{s.id} {s.name}" for s in stocks)]).casefold()
    links = {("subject", s.id) for s in subjects} | {("stock", s.id) for s in stocks}
    # Adjacent Chinese characters also match stories filed under different tags.
    headline = title or re.sub(r"^财联社\d+月\d+日电[，,]?", "", body[:60])
    links.update(("text", pair) for pair in re.findall(r"(?=([一-鿿]{2}))", headline))
    return Entry(article, search, links)


def calendar_entries(root):
    for day in JANUARY_DAYS:
        path = root / f"202601{day:02}.parquet"
        table = pq.ParquetFile(path).read(columns=COLUMNS)
        for row in table.to_pylist():
            published = row["published_at"].date()
            if published != date(2026, 1, day):
                raise ValueError("归档日期与文件名不一致")
            entry = make_entry(row)
            yield entry
            if day in PREVIEW_DAYS:
                copy = entry.article.model_copy(update={
                    "id": f"sample-{PREVIEW_MONTH}-{entry.article.id}",
                    "month": PREVIEW_MONTH, "day": PREVIEW_DAYS[day], "sample_source": published,
                })
                yield Entry(copy, entry.search, entry.links)


class Archive:
    def __init__(self, entries, months):
        self.entries = {month: [] for month in months}
        self.by_id = {}
        self.index = defaultdict(set)
        refs = {"subject": {}, "stock": {}}
        for entry in entries:
            item = entry.article
            if item.id in self.by_id:
                raise ValueError("归档中存在重复电报")
            self.entries[item.month].append(entry)
            self.by_id[item.id] = entry
            for link in entry.links:
                self.index[item.month, link].add(item.id)
            if not item.sample_source:
                refs["subject"].update((s.id, s) for s in item.subjects)
                refs["stock"].update((s.id, s) for s in item.stocks)
        for entries in self.entries.values():
            entries.sort(key=lambda e: (e.article.day, e.article.time, e.article.id), reverse=True)

        def most_frequent(kind):
            return sorted(refs[kind].values(), key=lambda r: -len(self.index[months[0], (kind, r.id)]))

        self.options = Options(subjects=most_frequent("subject"), stocks=most_frequent("stock"))

    def page(self, *, month=JANUARY, day=None, q="", subject=None, stock=None, channel="all",
             order="featured", offset=0, limit=50, ids=None, anchor=None):
        query = q.strip().casefold()
        saved = set(ids.split(",")) if ids is not None else None
        topics = {("subject", key) for key in subject or () if key}
        results = []
        counts = Counter()
        for entry in self.entries[month]:
            item = entry.article
            if day and item.day != day:
                continue
            if saved is not None and item.id not in saved:
                continue
            if topics and topics.isdisjoint(entry.links):
                continue
            if stock and ("stock", stock) not in entry.links:
                continue
            if query and query not in entry.search:
                continue
            # Source "all" is only one of the feeds. Count each article once.
            counts.update(c for c in item.channels if c != "all")
            counts["all"] += 1
            if channel == "all" or channel in item.channels:
                results.append(item)
        if order == "featured":
            results.sort(key=lambda a: a.level != "A")
        elif order == "oldest":
            results.reverse()
        # Keep the open article on screen while its topic chips are being selected.
        if anchor:
            position = next((i for i, item in enumerate(results) if item.id == anchor), 0)
            offset = position // limit * limit
        return NewsPage(items=results[offset:offset + limit], total=len(results),
                        offset=offset, counts=counts)

    def detail(self, article_id):
        current = self.by_id[article_id]
        # Avoid suggesting unrelated items just because both are market news.
        matches = defaultdict(Counter)
        for link in current.links:
            group = self.index[current.article.month, link]
            if link[0] == "subject" and len(group) > 500:
                continue
            for other in group:
                matches[other][link[0]] += 1

        ranked = []
        for key, counts in matches.items():
            words, stocks, topics = counts["text"], counts["stock"], counts["subject"]
            if key == article_id or not (stocks or words >= 3 or (topics and words)):
                continue
            article = self.by_id[key].article
            days = abs(article.day - current.article.day)
            score = (words + 4 * stocks + 2 * topics) / (1 + days * 0.2)
            ranked.append((score, article.day, article.time, key))
        ids = [row[-1] for row in sorted(ranked, reverse=True)[:5]]
        return Detail(article=current.article, related=[self.by_id[key].article for key in ids])


@lru_cache(maxsize=1)
def january_archive():
    return Archive(calendar_entries(data_root() / "parquet" / "cls" / "2026" / "01"),
                   [JANUARY, PREVIEW_MONTH])
