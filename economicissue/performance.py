"""Record observed publications and statistics in a private, transactional local ledger."""
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

from .homefeed import SLOTS, THUMBNAILS, allowed_question, is_question, thumbnail_next

KST = timezone(timedelta(hours=9))


def aware(value):
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("시각은 시간대를 포함해야 합니다 (+09:00)")
    return moment.astimezone(KST)


def blog_post_url(url):
    """Recognize public post URLs, not blog profile URLs."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"blog.naver.com", "m.blog.naver.com"}:
        return False
    path = parts.path.strip("/").split("/")
    if len(path) == 2 and path[0] == "zeuseric" and path[1].isdigit():
        return True
    from urllib.parse import parse_qs
    query = parse_qs(parts.query)
    return (parts.path.endswith("/PostView.naver") and query.get("blogId") == ["zeuseric"]
            and len(query.get("logNo", [])) == 1 and query["logNo"][0].isdigit())


def post_key(url):
    if not blog_post_url(url):
        raise ValueError("실제 zeuseric 게시물 URL을 입력하세요")
    from urllib.parse import parse_qs
    parts = urlsplit(url)
    return parts.path.strip("/").split("/")[-1] if parts.path.strip("/").split("/")[-1].isdigit() else parse_qs(parts.query)["logNo"][0]


class Ledger:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS publications (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS observations (
                post_id TEXT NOT NULL REFERENCES publications(id),
                window_hours INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(post_id, window_hours));
        """)
        return db

    def posts(self):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return sorted((json.loads(r[0]) for r in db.execute("SELECT data FROM publications")),
                          key=lambda p: aware(p["published_at"]))

    def register(self, row, policy):
        key = post_key(row["url"])
        if row["slot"] not in SLOTS or not row["title"].strip() or not row["topic_family"].strip():
            raise ValueError("실제 발행 제목·슬롯·소재 분야가 필요합니다")
        if not row.get("evidence", "").strip():
            raise ValueError("실제 발행 확인 근거가 필요합니다")
        when = aware(row["published_at"])
        if when > datetime.now(KST):
            raise ValueError("미래 발행은 실제 발행 이력에 기록할 수 없습니다")
        if row["slot"] != "redev_search":
            if row.get("thumbnail_style") not in THUMBNAILS or not row.get("title_type", "").strip():
                raise ValueError("실제 홈판형 제목·썸네일 유형이 필요합니다")
        if type(row.get("direct_experience", False)) is not bool:
            raise ValueError("직접 경험 여부는 참/거짓으로 기록하세요")
        if row.get("direct_experience") and not row.get("experience_confirmation", "").strip():
            raise ValueError("사용자가 확인한 실제 경험의 근거가 필요합니다")
        row = {**row, "post_id": key, "published_at": when.isoformat(), "question": is_question(row["title"])}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT data FROM publications WHERE id=?", (key,)).fetchone()
            if found:
                existing = json.loads(found[0])
                if existing["published_at"] != row["published_at"]:
                    raise ValueError("같은 게시물의 발행 시각이 다릅니다")
                if existing == row:
                    return row
            db.execute("INSERT INTO publications VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                       (key, json.dumps(row, ensure_ascii=False)))
        return row

    def observe(self, row, policy):
        config = policy["homefeed"]
        key = post_key(row["url"])
        hours = row["window_hours"]
        if type(hours) is not int or hours not in config["metric_windows_hours"]:
            raise ValueError("관측 시점은 24·72·168시간입니다")
        observed = aware(row["observed_at"])
        if observed > datetime.now(KST):
            raise ValueError("미래 관측값은 입력할 수 없습니다")
        views = row.get("views")
        if views is not None and (type(views) is not int or views < 0):
            raise ValueError("조회수는 음이 아닌 정수 또는 null입니다")
        if not row.get("evidence", "").strip():
            raise ValueError("네이버 통계 확인 위치·기록 근거가 필요합니다")
        traffic = row.get("traffic")
        if traffic is not None:
            if traffic["unit"] not in {"count", "percent"} or not isinstance(traffic["values"], dict):
                raise ValueError("유입 수/비중의 단위를 구분하세요")
            values = list(traffic["values"].values())
            if any(type(v) not in {int, float} or not math.isfinite(v) or v < 0 for v in values):
                raise ValueError("유입 수·비율은 음이 아닌 숫자여야 합니다")
            if traffic["unit"] == "count" and any(type(v) is not int for v in values):
                raise ValueError("유입 횟수는 정수여야 합니다")
            if traffic["unit"] == "percent" and sum(values) > 100.5:
                raise ValueError("유입 비중 합계는 100%를 초과할 수 없습니다")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT data FROM publications WHERE id=?", (key,)).fetchone()
            if not found:
                raise ValueError("먼저 실제 발행을 기록하세요")
            elapsed = (observed - aware(json.loads(found[0])["published_at"])).total_seconds() / 3600
            if elapsed < 0:
                raise ValueError("발행 전 통계를 기록할 수 없습니다")
            row = {**row, "post_id": key, "observed_at": observed.isoformat(),
                   "elapsed_hours": round(elapsed, 2),
                   "on_time": abs(elapsed - hours) <= config["metric_tolerance_hours"]}
            existing = db.execute("SELECT data FROM observations WHERE post_id=? AND window_hours=?", (key, hours)).fetchone()
            if existing and abs(json.loads(existing[0])["elapsed_hours"] - hours) < abs(elapsed - hours):
                raise ValueError("이미 목표 시각에 더 가까운 관측값이 있습니다")
            db.execute("INSERT INTO observations VALUES (?,?,?) ON CONFLICT(post_id, window_hours) DO UPDATE SET data=excluded.data",
                       (key, hours, json.dumps(row, ensure_ascii=False)))
        return row

    def observations(self):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT data FROM observations")]


def plan(posts, policy, now=None):
    now = now or datetime.now(KST)
    monday = (now - timedelta(days=now.weekday())).date()
    posts = [p for p in posts if aware(p["published_at"]) <= now]
    week = [p for p in posts if aware(p["published_at"]).date() >= monday]
    today = [p for p in week if aware(p["published_at"]).date() == now.date()]
    home = [p for p in week if p["slot"] != "redev_search"]
    experiences = sum(p.get("direct_experience", False) for p in home)
    comparisons = sum(bool(p.get("official_comparison")) for p in week if p["slot"] == "economic_issue")
    return {"slots_remaining": [s for s in SLOTS if not any(p["slot"] == s for p in today)],
            "question_allowed": allowed_question(posts, policy),
            "thumbnail_style": thumbnail_next(posts, policy),
            "direct_experience_remaining": max(0, policy["homefeed"]["direct_experience_per_week"] - experiences),
            "comparison_issue_remaining": max(0, policy["homefeed"]["comparison_issue_per_week"] - comparisons),
            "week_start": str(monday),
            "used_topic_keys": [p["topic_key"] for p in posts if p.get("topic_key")]}


def weekly_review(posts, observations, policy, end=None):
    end = end or datetime.now(KST).date()
    start = end - timedelta(days=6)
    # Review posts published in the week; incomplete/missed windows stay visible.
    selected = [p for p in posts if start <= aware(p["published_at"]).date() <= end]
    by_post = {p["post_id"]: p for p in selected}
    cutoff = datetime.now(KST)
    data = [o for o in observations if o["post_id"] in by_post and aware(o["observed_at"]) <= cutoff]
    results = {}
    for hours in policy["homefeed"]["metric_windows_hours"]:
        window = [o for o in data if o["window_hours"] == hours]
        records = [o for o in window if o["on_time"] and o.get("views") is not None]
        recorded = {o["post_id"] for o in records}
        pending = sum(p["post_id"] not in recorded and cutoff < aware(p["published_at"]) +
                      timedelta(hours=hours + policy["homefeed"]["metric_tolerance_hours"]) for p in selected)
        grouped = {}
        for field in ("slot", "topic_family", "title_type", "thumbnail_style"):
            groups = {}
            for observation in records:
                name = by_post[observation["post_id"]].get(field, "미분류")
                groups.setdefault(name, []).append(observation["views"])
            grouped[field] = {name: {"n": len(v), "median": median(v), "mean": round(sum(v)/len(v), 1)}
                              for name, v in groups.items()}
        ranked = sorted(records, key=lambda x: x["views"], reverse=True)
        results[str(hours)] = {"observed": len(records), "pending": pending, "missing_or_late": len(selected)-len(records)-pending,
                               "late_observations": sum(not o["on_time"] for o in window),
                               "groups": grouped,
                               "top": [{"title": by_post[o["post_id"]]["title"], "views": o["views"],
                                        "url": by_post[o["post_id"]]["url"], "traffic": o.get("traffic")}
                                       for o in ranked[:max(1, (len(ranked)+4)//5)]]}
    home = [p for p in selected if p["slot"] != "redev_search"]
    return {"start": str(start), "end": str(end), "published": len(selected),
            "slots": {s: sum(p["slot"] == s for p in selected) for s in SLOTS},
            "question_share": 100 * sum(p["question"] for p in home) / len(home) if home else None,
            "thumbnail_counts": {s: sum(p.get("thumbnail_style") == s for p in home) for s in THUMBNAILS},
            "direct_experience": sum(p.get("direct_experience", False) for p in home),
            "windows": results, "observations": data,
            "note": "선택한 주의 발행 코호트. 아직 도래하지 않은 관측은 pending. 7일 성과는 해당 주 종료 7일 뒤의 재리뷰도 필요. 동일 경과 시간만 비교하며 노출·CTR을 추정하지 않음."}
