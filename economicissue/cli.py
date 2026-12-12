import argparse
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .sources import Collector, compact, discover, request
from .direct import date_iso, kosis_data
from .writer import draft_schema, generate, validate, writing_rules
from .voice import narrative_review
from .editorial import assess, SIGNALS
from .render import render
from .formatting import format_post
from .delivery import delivery_check, write_delivery, write_preview
from .quality import check_publication
from .topics import make_choices, choose
from .homefeed import official_source, validate_draft
from .performance import Ledger, plan, weekly_review
from .redev_feed import read_candidates, prepare_context

KST = timezone(timedelta(hours=9))


def read(path, default=None):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def fingerprint(text):
    return hashlib.sha256("".join(text.split()).encode()).hexdigest()


def recent_history(path, days):
    cutoff = (datetime.now(KST) - timedelta(days=days)).isoformat()
    return [r for r in read(path, []) if r["date"] >= cutoff]


def prepare(args, policy):
    collector = Collector(policy, ".cache")
    candidates, errors = discover(collector, args.url)
    history = recent_history("state/history.json", policy["duplicate_days"])
    used = {u for r in history for u in r["urls"]}
    hashes = {h for r in history for h in r["hashes"]}
    evidence, budget = [], policy["evidence_chars"]
    for series in policy.get("kosis_series", []):
        try:
            key = os.getenv("KOSIS_API_KEY")
            if not key:
                raise ValueError("KOSIS_API_KEY 필요")
            records = kosis_data(series, key, request)
            text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
            excerpt = compact(text, policy["keywords"], min(budget, policy["source_chars"]))
            digest = fingerprint(text)
            if digest in hashes or len(evidence) >= policy["source_limit"] or budget < 300:
                continue
            evidence.append({"id": f"s{len(evidence)+1}", "provider": "kosis-api", "kind": "statistics",
                             "title": series["title"], "url": series["source_url"], "hash": digest,
                             "text": excerpt, "published": "", "retrieved": datetime.now(KST).isoformat()})
            budget -= len(excerpt)
        except (OSError, ValueError, KeyError) as e:
            errors.append("KOSIS API: " + type(e).__name__)
    pool = []
    run_hashes = set()
    for candidate in candidates[:policy.get("fetch_limit", 12)]:
        reusable = bool(policy.get("homefeed") and official_source(candidate, policy))
        if candidate["url"] in used and not reusable:
            continue
        try:
            source = collector.extract(candidate["url"])
            source["published"] = source["published"] or candidate.get("published", "")
            if source["published"]:
                normalized = date_iso(source["published"])
                published = datetime.fromisoformat(normalized) if normalized else None
                if published is None:
                    raise ValueError("원문 날짜 해석 불가")
                if published.tzinfo is None:
                    published = published.replace(tzinfo=KST)
                age = (datetime.now(KST) - published).days
                maximum = policy["max_age_days"] if candidate["kind"] in {"news", "community"} else policy.get("report_age_days", 120)
                if candidate["kind"] != "manual" and (age < 0 or age > maximum):
                    continue
            digest = fingerprint(source["text"])
            reusable = bool(policy.get("homefeed") and official_source(source, policy))
            if digest in run_hashes or (not reusable and (source["url"] in used or digest in hashes)):
                continue
            source["title"] = source["title"] or candidate["title"]
            source.update(kind=candidate["kind"], provider=candidate.get("provider", "manual"),
                          hash=digest, date_verified=bool(source["published"]),
                          editorial=assess(source["title"], source["text"], policy))
            pool.append(source)
            run_hashes.add(digest)
        except (OSError, ValueError, ImportError) as e:
            errors.append(f"{candidate['url']}: {type(e).__name__}")
    ranked = sorted(pool, key=lambda s: (
        bool(policy.get("homefeed") and official_source(s, policy)), s["editorial"]["score"]), reverse=True)
    for source in ranked:
        if len(evidence) >= policy["source_limit"] or budget < 300:
            break
        keywords = policy["keywords"] + [word for words in SIGNALS.values() for word in words]
        excerpt = compact(source["text"], keywords, min(budget, policy["source_chars"]))
        source = {**source, "id": f"s{len(evidence)+1}", "text": excerpt}
        evidence.append(source)
        budget -= len(excerpt)
    # Keep bounded evidence for all verified choices, not just the automatically ranked brief.
    research = {"created": datetime.now(KST).isoformat(), "sources": [
        {**source, "id": f"r{number}", "text": compact(source["text"], policy["keywords"], policy["source_chars"])}
        for number, source in enumerate(ranked, 1)]}
    write("output/research.json", research)
    write("output/topic_candidates.json", [{"url": s["url"], "title": s["title"],
          "provider": s["provider"], "kind": s["kind"], "editorial": s["editorial"],
          "selected_for_brief": any(e["url"] == s["url"] for e in evidence)} for s in ranked])
    write("output/collection_status.json", {"providers": collector.statuses, "errors": errors,
          "candidates": len(candidates), "extracted": len(evidence)})
    if not evidence:
        write("output/collection_errors.json", errors)
        raise ValueError("확인 가능한 원문이 없습니다. output/collection_status.json에서 출처별 상태를 확인하세요")
    brief = {"created": datetime.now(KST).isoformat(), "sources": evidence,
             "card_count": policy["image_count"] - 1, "collection_errors": errors}
    write("output/brief.json", brief)
    Path("output/instructions.txt").write_text(writing_rules(policy), encoding="utf-8")
    write("output/schema.json", draft_schema(policy))
    print(f"원문 {len(evidence)}개 / 근거 {sum(len(s['text']) for s in evidence)}자: output/brief.json")
    return brief


def finish(result, brief, policy, captures, ledger=None):
    post, sources = format_post(result["post"], policy), brief["sources"]
    selection = brief.get("selection")
    assessment = (selection or {}).get("case") or brief.get("assessment")
    if policy.get("homefeed") and assessment and assessment.get("comparison"):
        sources = [{**s, "kind": "statistics"} if s["id"] == assessment["root_source_id"] else s for s in sources]
    validate(post, sources, policy["image_count"], policy, captures)
    if selection and (post["title"] != selection["title"] or post["topic_key"] != selection["topic_key"]):
        raise ValueError("선택한 제목·소재가 변경되었습니다")
    if policy.get("homefeed"):
        assessment = (selection or {}).get("case") or brief.get("assessment")
        if not assessment:
            raise ValueError("홈판형 제작에는 원문에 연결된 70점 이상 소재 평가가 필요합니다")
        plan_snapshot = plan((ledger or Ledger("state/homefeed.sqlite3")).posts(), policy)
        post["homefeed"] = validate_draft(post, sources, assessment, plan_snapshot, policy)
        post["thumbnail_from_card"] = False
        context = brief.get("redev_context")
        post["homefeed"]["slot"] = "redev_homefeed" if context else "economic_issue"
        post["homefeed"]["official_comparison"] = assessment.get("comparison") is not None
        if context:
            post["related_posts"] = context["related_posts"]
            post["homefeed"]["redev_candidate_id"] = context["candidate_id"]
            post["homefeed"]["redev_context"] = context
    # The brief can be passed to a model without retrieving entire documents again.
    used_ids = {sid for p in post["paragraphs"] + post["cards"] for sid in p["source_ids"]}
    cited = [s for s in sources if s["id"] in used_ids]
    if policy.get("homefeed") and assessment["root_source_id"] not in used_ids:
        raise ValueError("소재를 평가한 공식/사연 원문이 실제 본문에 사용되어야 합니다")
    if not cited:
        raise ValueError("사용한 출처가 없습니다")
    digest = fingerprint(post["topic_key"])[:12]
    destination = Path("output") / digest
    history = recent_history("state/history.json", policy["duplicate_days"])
    if destination.exists() or any(r["topic_key"] == post["topic_key"] for r in history) or (policy.get("homefeed") and post["topic_key"] in plan_snapshot["used_topic_keys"]):
        raise ValueError("이미 제작한 주제입니다. 기존 결과를 확인하세요")
    if (captures or any(c.get("visual") == "evidence" for c in post["cards"])) and not policy["capture"]:
        raise ValueError("캡처 설정을 활성화해야 합니다")
    # Publish only a complete bundle; a failed render leaves no partial final set.
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="bundle-", dir="output"))
    try:
        files = render(post, sources, staging, captures, policy)
        lines = [post["title"], "", "[이미지 01_thumbnail.png]", ""]
        for number, paragraph in enumerate(post["paragraphs"], 1):
            lines.extend([paragraph["text"].strip(), ""])
            for i, card in enumerate(post["cards"], 2):
                if card["after"] == number:
                    lines.extend([f"[이미지 {i:02d}_body.png]", ""])
        lines += ["자료 출처", ""] + [f"{s['id']}: {s['title']}\n{s['url']}" for s in cited]
        if post.get("related_posts"):
            lines += ["", "관련 단지 분석 글"] + [item["url"] for item in post["related_posts"]]
        if post.get("hashtags"):
            lines += ["", " ".join(post["hashtags"])]
        (staging / "post.txt").write_text("\n".join(lines), encoding="utf-8")
        write(staging / "review.json", {**check_publication(post, policy),
              "selection": selection,
              "warnings": post["warnings"], "usage": result.get("usage", {}),
              "model": result.get("model", "manual"),
              "editorial": post.get("editorial", {}),
              "homefeed": post.get("homefeed"),
              "narrative_review": narrative_review(post),
              "note": "출처 연결·형식은 자동 검사. 의미 일치와 캡처 이용 조건은 게시 전 검토 필요.",
              "captures": captures})
        write(staging / "sources.json", [{k: v for k, v in s.items() if k != "text"} for s in cited])
        write(staging / "draft.json", post)
        write_delivery(staging, post["title"], files, post)
        write_preview(staging, post, sources, files)
        write(staging / "manifest.json", {"topic_key": post["topic_key"], "images": files,
              "post": "post.txt", "copyable_post": "copyable_post.md",
              "delivery": "delivery.json", "generation_jobs": "image-generation.json", "preview": "preview.html",
              "delivery_status": "pending_generation_and_native_attachment",
              "capture_failures": "capture_failures.json"})
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    history.append({"date": datetime.now(KST).isoformat(), "topic_key": post["topic_key"],
                    "urls": [s["url"] for s in cited], "hashes": [s["hash"] for s in cited],
                    "homefeed": post.get("homefeed")})
    write("state/history.json", history)
    print(f"원고·이미지 입력 준비: {destination}/post.txt / {len(files)}장")
    print("전달 대기: image-generation.json의 실제 이미지 생성과 원문 PNG의 묶음 첨부가 필요합니다")


def main():
    parser = argparse.ArgumentParser(description="이슈 탐색 → 원고 → 이미지 패키지")
    parser.add_argument("command", choices=["prepare", "topics", "draft", "build", "run", "delivery-check", "redev-topics", "homefeed-plan", "record-publication", "record-metrics", "weekly-review"])
    parser.add_argument("--policy", default="policy.json")
    parser.add_argument("--url", action="append", default=[], help="자동 탐색 대신 사용할 실제 원문; 반복 가능")
    parser.add_argument("--brief", default="output/brief.json")
    parser.add_argument("--draft", help="수동 작성 JSON; build에서 필수")
    parser.add_argument("--captures", help="선택한 카드의 캡처 명세 JSON 파일")
    parser.add_argument("--candidate", type=int, help="사용자가 선택한 후보 번호")
    parser.add_argument("--topic-count", type=int, help="서로 다른 사건을 기준으로 제안할 주제의 최대 개수")
    parser.add_argument("--candidates", default="output/title_candidates.json")
    parser.add_argument("--research", default="output/research.json")
    parser.add_argument("--bundle", help="delivery-check에서 검사할 결과 폴더")
    parser.add_argument("--delivery-observations", help="실제 첨부 도구의 결과를 옮긴 JSON 파일")
    parser.add_argument("--ledger", default="state/homefeed.sqlite3", help="실제 발행·성과 기록 DB (비공개 보관)")
    parser.add_argument("--record", help="발행 또는 통계 관측 JSON")
    parser.add_argument("--week-end", help="주간 리뷰의 마지막 날짜 (YYYY-MM-DD)")
    parser.add_argument("--assessment", help="수동 원고의 원문 발췌 포함 홈판 소재 평가 JSON")
    parser.add_argument("--redev-data", help="공유 저장소 data/redev 디렉터리")
    parser.add_argument("--redev-candidate", help="공유 DB 홈판 후보 ID")
    parser.add_argument("--redev-review", help="원문 재검증 및 관련 발행 글 확인 JSON")
    parser.add_argument("--author-notes", help="사용자가 확인한 판단·경험 메모 파일")
    args = parser.parse_args()
    try:
        if args.command == "delivery-check":
            if not args.bundle:
                raise ValueError("delivery-check에는 --bundle이 필요합니다")
            observations = read(args.delivery_observations) if args.delivery_observations else None
            if args.delivery_observations and observations is None:
                raise ValueError("첨부 관찰 기록 파일을 읽을 수 없습니다")
            result = delivery_check(args.bundle, observations)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if any(image["file_status"] == "invalid" for image in result["images"]):
                raise SystemExit(1)
            return
        policy = read(args.policy)
        if not policy or policy["image_count"] not in range(3, 7):
            raise ValueError("policy.json과 이미지 개수(3~6)를 확인하세요")
        if policy.get("length") and not 0 < policy["length"]["min"] <= policy["length"]["target"] <= policy["length"]["max"]:
            raise ValueError("원고 길이 설정을 확인하세요")
        ledger = Ledger(args.ledger)
        if args.command == "homefeed-plan":
            print(json.dumps(plan(ledger.posts(), policy), ensure_ascii=False, indent=2))
            return
        if args.command in {"record-publication", "record-metrics"}:
            row = read(args.record) if args.record else None
            if not row:
                raise ValueError("--record에 실제 발행/통계 관측 JSON을 지정하세요")
            if args.command == "record-publication":
                if args.bundle:
                    draft = read(Path(args.bundle) / "draft.json")
                    meta = draft["homefeed"]
                    row = {"title": draft["title"], "slot": meta["slot"],
                           "thumbnail_style": meta["thumbnail_style"],
                           "official_comparison": meta["official_comparison"],
                           "redev_candidate_id": meta.get("redev_candidate_id"),
                           "topic_key": draft["topic_key"], **row}
                result = ledger.register(row, policy)
            else:
                result = ledger.observe(row, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "weekly-review":
            end = datetime.fromisoformat(args.week_end).date() if args.week_end else None
            result = weekly_review(ledger.posts(), ledger.observations(), policy, end)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "redev-topics":
            if not args.redev_data:
                raise ValueError("--redev-data에 공유 DB 디렉터리를 지정하세요")
            used = {p.get("redev_candidate_id") for p in ledger.posts()}
            candidates = [c for c in read_candidates(args.redev_data) if c["candidate_id"] not in used]
            print(json.dumps(candidates, ensure_ascii=False, indent=2))
            return
        if args.command == "prepare":
            brief = prepare(args, policy)
            if args.assessment:
                brief["assessment"] = read(args.assessment)
            if args.redev_candidate:
                if not (args.redev_data and args.redev_review):
                    raise ValueError("재건축 후보에는 공유 데이터와 재검증 기록이 필요합니다")
                brief["redev_context"] = prepare_context(args.redev_data, args.redev_candidate,
                                                        read(args.redev_review), brief["sources"], policy)
            if args.author_notes:
                brief["author_notes"] = Path(args.author_notes).read_text(encoding="utf-8")
            if policy.get("homefeed"):
                brief["homefeed_plan"] = plan(ledger.posts(), policy)
                write(args.brief, brief)
            return
        if args.command == "topics" or (args.command == "run" and args.candidate is None):
            prepare(args, policy)
            research = read(args.research)
            choices = make_choices(research, policy, ".cache", args.topic_count,
                                   plan(ledger.posts(), policy) if policy.get("homefeed") else None)
            write(args.candidates, choices)
            if not choices["candidates"]:
                print("확인한 원문에서 독자의 구체적인 돈 문제와 연결되는 주제 후보가 없습니다")
                return
            for c in choices["candidates"]:
                root = next(s for s in research["sources"] if s["id"] == c["root_source_id"])
                print(f"{c['number']}. {c['title']}\n   {root['published']} · {root['url']}\n"
                      f"   {c['angle']} · {c['audience']}\n   {c['reader_question']}\n"
                      f"   대표 이미지 — {c['thumbnail_idea']}"
                      + (f"\n   소재 평가 {c['case']['score']}점" if policy.get("homefeed") else ""))
            print("후보 번호를 고른 뒤 economicissue draft --candidate 번호 로 제작하세요")
            return
        if args.command in ("draft", "run"):
            if args.candidate is None:
                raise ValueError("먼저 topics 실행 후 --candidate 번호로 제목을 선택하세요")
            research, choices = read(args.research), read(args.candidates)
            if not research or not choices:
                raise ValueError("먼저 topics로 제목 후보와 근거를 준비하세요")
            selection, sources = choose(choices, research, args.candidate, policy)
            if policy.get("homefeed"):
                selection["homefeed_plan"] = plan(ledger.posts(), policy)
            if args.author_notes:
                selection["author_notes"] = Path(args.author_notes).read_text(encoding="utf-8")
            brief = {"created": datetime.now(KST).isoformat(), "sources": sources,
                     "selection": selection, "card_count": policy["image_count"] - 1}
            write(args.brief, brief)
            result = generate(sources, policy, ".cache", selection)
            write("output/selected_draft.json", result["post"])
        else:
            if not args.draft:
                raise ValueError("build에는 --draft draft.json이 필요합니다")
            brief = read(args.brief)
            if not brief:
                raise ValueError("먼저 prepare 또는 draft로 근거 자료를 준비하세요")
            result = {"post": read(args.draft)}
        if args.assessment and not brief.get("selection"):
            brief["assessment"] = read(args.assessment)
        finish(result, brief, policy, read(args.captures, []) if args.captures else [], ledger)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"중단: {error}\n")


if __name__ == "__main__":
    main()

