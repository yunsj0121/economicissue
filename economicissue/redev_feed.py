"""Read the shared redev database; source documents remain the evidence."""
import json
from pathlib import Path

from .performance import blog_post_url


def _load(path):
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("schema_version") != 1:
        raise ValueError(f"재건축 데이터 버전 미지원: {path.name}")
    return data


def read_candidates(directory):
    root = Path(directory).resolve()
    index = _load(root / "index.json")
    candidates = _load(root / "homefeed-candidates.json")
    complexes = {}
    for row in index["complexes"]:
        cid = row["complex_id"]
        # Producer paths are relative to its repository root. Resolve locally to the data directory.
        path = root / "complexes" / f"{cid}.json"
        if path.resolve().parent != (root / "complexes").resolve():
            raise ValueError("잘못된 단지 ID")
        data = _load(path)
        if data["complex_id"] != cid or cid in complexes:
            raise ValueError("단지 인덱스 참조 불일치")
        complexes[cid] = data
    result = []
    seen = set()
    for candidate in candidates["candidates"]:
        cid = candidate["candidate_id"]
        if cid in seen:
            raise ValueError("중복 재건축 홈판 후보")
        seen.add(cid)
        facts, links, sources = [], {}, {}
        for ref in candidate["fact_refs"]:
            complex_id = ref["complex_id"]
            data = complexes[complex_id]
            matches = [f for f in data["facts"] if f["fact_id"] == ref["fact_id"]]
            if len(matches) != 1:
                raise ValueError("재건축 사실 참조가 없거나 중복됩니다")
            fact = matches[0]
            facts.append({**fact, "complex_id": complex_id, "complex_name": data["name"]})
            for sid in fact["source_ids"]:
                sources[(complex_id, sid)] = {**data["sources"][sid], "complex_id": complex_id, "source_id": sid}
            link = data["search_post"].get("url")
            links[complex_id] = {"name": data["name"], "url": link if link and blog_post_url(link) else None,
                                 "status": data["search_post"]["status"]}
        if not facts:
            raise ValueError("재건축 홈판 후보 근거 없음")
        result.append({**candidate, "facts": facts, "sources": list(sources.values()),
                       "search_posts": links, "database_date": index["updated_at"],
                       "note": "원자료 재검증 및 발행 링크 확인 후 사용. DB 값만으로 공식 수치 확정 금지."})
    return result


def prepare_context(directory, candidate_id, review, sources, policy):
    """Map each cited DB fact to an actually re-read source and related post."""
    from .homefeed import official_source
    candidates = [c for c in read_candidates(directory) if c["candidate_id"] == candidate_id]
    if len(candidates) != 1:
        raise ValueError("재건축 홈판 후보 ID를 확인하세요")
    candidate = candidates[0]
    if candidate.get("used_at") or candidate.get("issue_post_url"):
        raise ValueError("공유 DB에서 이미 사용한 홈판 후보입니다")
    if not review.get("checks", "").strip():
        raise ValueError("후보의 required_checks 및 최신 원문 재검증 결과를 기록하세요")
    by_id = {s["id"]: s for s in sources}
    required = {(f["complex_id"], f["fact_id"]) for f in candidate["facts"]}
    checked = set()
    for fact in review["facts"]:
        key = (fact["complex_id"], fact["fact_id"])
        source = by_id.get(fact["source_id"])
        excerpt = " ".join(fact["excerpt"].split())
        if key not in required or key in checked or source is None or not official_source(source, policy):
            raise ValueError("재건축 사실은 공식 원문에 각각 연결해야 합니다")
        if len(excerpt) < 12 or excerpt not in " ".join(source["text"].split()):
            raise ValueError("재건축 원문 재검증 발췌 불일치")
        if not fact.get("conclusion", "").strip():
            raise ValueError("수치의 확인·추정·미확인 상태를 재검증한 결과가 필요합니다")
        checked.add(key)
    if checked != required:
        raise ValueError("재건축 후보의 모든 참조 사실을 재검증하세요")
    links = review["related_posts"]
    if {item["complex_id"] for item in links} != set(candidate["search_posts"]):
        raise ValueError("관련 단지별 실제 발행 글이 필요합니다")
    for item in links:
        if not blog_post_url(item["url"]) or not item.get("verification", "").strip():
            raise ValueError("확인된 단지 검색형 게시물 URL 및 확인 기록이 필요합니다")
    return {"candidate_id": candidate_id, "topic": candidate["topic"], "database_date": candidate["database_date"],
            "required_checks": candidate["required_checks"], "review": review, "related_posts": links}
