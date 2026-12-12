"""Home-feed editorial policy: sourced comparisons and planned title/image variants."""
import re
from urllib.parse import urlsplit

SLOTS = ("redev_search", "redev_homefeed", "economic_issue")
THUMBNAILS = ("number", "photo", "keyword")
SCORE_FIELDS = ("self_comparison", "audience", "curiosity", "author_value", "timeliness")
COMPARISON_FIELDS = ("metric", "measure", "population", "period", "unit", "groups", "latest_check")


def official_source(source, policy):
    host = urlsplit(source.get("url", "")).hostname or ""
    return any(host == domain or host.endswith("." + domain)
               for domain in policy.get("homefeed", {}).get("official_domains", []))


def source_age_limit(source, policy):
    if official_source(source, policy) and source.get("kind") in {"official", "statistics", "report", "manual"}:
        return policy["homefeed"]["official_report_max_age_days"]
    return policy["max_age_days"]


def score_review(review, source, policy):
    """Compute the score ourselves; the assessment is editorial, not predicted traffic."""
    limits = policy["homefeed"]["score_weights"]
    ratings = review["ratings"]
    if set(ratings) != set(limits) or any(type(v) is not int or not 0 <= v <= limits[k]
                                         for k, v in ratings.items()):
        raise ValueError("홈판 소재 항목별 점수와 배점을 확인하세요")
    excerpt = " ".join(review["excerpt"].split())
    if len(excerpt) < 12 or excerpt not in " ".join(source["text"].split()):
        raise ValueError("홈판 평가의 원문 발췌가 일치하지 않습니다")
    if not review.get("reason", "").strip():
        raise ValueError("홈판 점수의 판단 이유가 필요합니다")
    comparison = review.get("comparison")
    if comparison is not None:
        if not official_source(source, policy):
            raise ValueError("통계 비교의 주된 출처는 공식 자료여야 합니다")
        if not all(isinstance(comparison.get(k), str) and comparison[k].strip()
                   for k in COMPARISON_FIELDS):
            raise ValueError("통계 비교 대상·측정값·기간·단위·최신판 확인 기록이 필요합니다")
        if comparison["measure"] not in {"mean", "median", "mean_vs_median", "distribution", "rate", "total", "other"}:
            raise ValueError("평균·중앙값·분포 등 통계 유형을 구분하세요")
    return sum(ratings.values())


def is_question(title):
    text = title.rstrip(" .…!。！")
    return "?" in text or "？" in text or bool(re.search(r"(?:일까|할까|될까|인가|일까요|할까요|인가요|어떨까|얼마나|왜일까)$", text))


def allowed_question(posts, policy):
    config = policy["homefeed"]
    recent = [p for p in posts if p["slot"] != "redev_search"][-(config["title_window"] - 1):]
    return (sum(is_question(p["title"]) for p in recent) + 1) * 100 <= (
        (len(recent) + 1) * config["question_max_percent"])


def thumbnail_next(posts, policy):
    """Largest shortfall from the target allocation over recent actual publications."""
    config = policy["homefeed"]
    recent = [p for p in posts if p["slot"] != "redev_search" and p.get("thumbnail_style") in THUMBNAILS]
    recent = recent[-config["title_window"]:]
    return max(config["thumbnail_weights"], key=lambda style: (
        (len(recent) + 1) * config["thumbnail_weights"][style] / 100
        - sum(p["thumbnail_style"] == style for p in recent)))


def validate_draft(post, sources, assessment, plan, policy):
    root = next((s for s in sources if s["id"] == assessment["root_source_id"]), None)
    if root is None:
        raise ValueError("홈판 평가가 실제 원문에 연결되지 않았습니다")
    score = score_review(assessment, root, policy)
    if score < policy["homefeed"]["min_score"]:
        raise ValueError(f"소재 평가 {score}점: {policy['homefeed']['min_score']}점 이상만 제작합니다")
    metadata = post.get("homefeed", {})
    criterion = metadata.get("opening_criterion", "").strip()
    first = post["paragraphs"][0]["text"]
    if not criterion or " ".join(criterion.rstrip(".。．").split()) not in " ".join(first.split()):
        raise ValueError("첫 문단에 실제 작성한 판단 기준을 기록하세요")
    if is_question(post["title"]) and not plan["question_allowed"]:
        raise ValueError("최근 홈판형 발행 이력의 질문형 20% 한도: 다른 제목을 선택하세요")
    style = metadata.get("thumbnail_style")
    if style not in THUMBNAILS:
        raise ValueError("썸네일 유형(숫자·사진·핵심어)을 지정하세요")
    if style == "number" and not re.search(r"\d", post["thumbnail"]):
        raise ValueError("숫자형 썸네일에는 확인된 핵심 숫자가 필요합니다")
    if re.sub(r"\W", "", post["thumbnail"]) == re.sub(r"\W", "", post["title"]):
        raise ValueError("홈판 썸네일에 제목 전체를 반복하지 마세요")
    return {**metadata, "score": score, "assessment": assessment, "question": is_question(post["title"]),
            "planned_thumbnail_style": plan["thumbnail_style"],
            "direct_experience": False, "experience_review": "user_confirmation_required"}


def thumbnail_instructions(style):
    return {
        "number": "핵심 숫자·단위와 짧은 조건을 크게, 제목 전체 반복 금지.",
        "photo": "사진이 중심인 자연스러운 디자인. 필요한 경우에만 짧은 확정 문구. AI 사진을 실제 현장·공식 증빙으로 표시하지 않는다.",
        "keyword": "제목의 핵심어만 짧게 강조. 제목 전체 반복 금지.",
    }.get(style, "")
