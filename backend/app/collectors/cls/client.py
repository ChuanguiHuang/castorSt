"""Single-page CLS v1 requests. Adapted from InphinitiZ/cls-telegraph (see LICENSE.cls-telegraph)."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from time import sleep

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InvalidHeader
from urllib3.util.retry import Retry


URL = "https://www.cls.cn/v1/roll/get_roll_list"
MAX_COUNT = 50


@dataclass(frozen=True)
class Page:
    channel: str
    last_time: int
    fetched_at: datetime
    rows: list
    retries: int = 0
    error: str | None = None


def request_params(category, last_time, count):
    if not 1 <= count <= MAX_COUNT or last_time <= 0:
        raise ValueError("每页应为 1 至 50 条，last_time 应为正整数")
    params = {
        "app": "CailianpressWeb", "os": "web", "sv": "8.4.6", "refresh_type": "1",
        "rn": str(count), "last_time": str(last_time), "category": category,
    }
    query = "&".join(f"{key}={params[key]}" for key in sorted(params))
    digest = hashlib.sha1(query.encode()).hexdigest()
    params["sign"] = hashlib.md5(digest.encode()).hexdigest()
    return params


def roll_data(body):
    if not isinstance(body, dict):
        raise ValueError("接口响应不是对象")
    if body.get("errno") not in (None, 0, "0"):
        raise ValueError(f"财联社返回 errno={body['errno']}")
    data = body.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("roll_data"), list):
        raise ValueError("接口缺少有效的 data.roll_data 列表")
    return data["roll_data"]


class CLSRetry(Retry):
    """Use the existing retry budget, with a nonzero first delay for HTTP 429."""

    def sleep(self, response=None):
        if response is None or response.status != 429:
            return super().sleep(response)
        attempt = sum(item.status == 429 for item in self.history)
        try:
            requested = self.get_retry_after(response) or 0
        except InvalidHeader:
            requested = 0
        delay = max(requested, 5 * 3 ** max(0, attempt - 1))
        print(f"财联社 HTTP 429，等待 {delay:g} 秒后重试当前页", flush=True)
        sleep(delay)


class CLSClient(requests.Session):
    def __init__(self):
        super().__init__()
        self.headers.update({
            "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            "Referer": "https://www.cls.cn/telegraph",
            "Accept": "application/json, text/plain, */*",
        })
        self.cooldown = 0.0
        retry = CLSRetry(total=3, backoff_factor=0.4, allowed_methods={"GET"},
                         status_forcelist=(429, 500, 502, 503, 504), raise_on_status=False)
        self.mount("https://www.cls.cn/", HTTPAdapter(max_retries=retry))

    def fetch_page(self, channel, category, last_time, count=MAX_COUNT):
        params = request_params(category, last_time, count)
        retries = 0
        try:
            response = self.get(URL, params=params, timeout=10)
            history = response.raw.retries.history
            retries = len(history)
            response.raise_for_status()
            rows = roll_data(response.json())
            if any(item.status == 429 for item in history):
                self.cooldown = max(2.0, self.cooldown * 2)
                self.cooldown = min(30.0, self.cooldown)
                print(f"限流后请求成功，后续页先等待 {self.cooldown:g} 秒，再逐步恢复", flush=True)
            elif self.cooldown:
                self.cooldown /= 2
        except (requests.RequestException, ValueError) as exc:
            return Page(channel, last_time, datetime.now(UTC), [], retries, str(exc))
        return Page(channel, last_time, datetime.now(UTC), rows, retries)
