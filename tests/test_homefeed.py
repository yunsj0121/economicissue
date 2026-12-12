import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from economicissue.homefeed import allowed_question, score_review, thumbnail_next, validate_draft
from economicissue.performance import KST, Ledger, plan, weekly_review
from economicissue.redev_feed import read_candidates, prepare_context
from economicissue.topics import root_eligible, make_choices, topic_key

POLICY = json.loads((Path(__file__).parents[1] / "policy.json").read_text())
EXCERPT = "테스트 전용 가상 공식 자료에서 연령별 가구 자산을 비교한 문장이다"
SOURCE = {"id": "s1", "url": "https://mods.go.kr/test-fixture", "kind": "report",
          "text": EXCERPT, "title": "테스트 가상 통계 연령별 자산",
          "published": (datetime.now(KST) - timedelta(days=90)).isoformat(), "date_verified": True}
REVIEW = {"root_source_id": "s1", "excerpt": EXCERPT, "ratings": {"self_comparison": 25, "audience": 20,
          "curiosity": 15, "author_value": 12, "timeliness": 8}, "reason": "가상 점검",
          "comparison": {"metric": "순자산", "measure": "mean_vs_median", "population": "가구",
                         "period": "가상 기간", "unit": "만원", "groups": "연령별", "latest_check": "테스트"}}
DRAFT = {"title": "40대 가구의 자산을 비교해 봤다", "thumbnail": "자산 3억",
         "paragraphs": [{"text": "주거비를 먼저 비교한다\n\n다른 내용", "source_ids": ["s1"]}],
         "homefeed": {"opening_criterion": "주거비를 먼저 비교한다", "thumbnail_style": "number"}}


class HomefeedTest(unittest.TestCase):
    def test_official_priority_scoring_and_statistical_mean_median(self):
        self.assertTrue(root_eligible(SOURCE, POLICY))
        self.assertFalse(root_eligible({**SOURCE, "url": "https://example.com/test"}, POLICY))
        self.assertEqual(score_review(REVIEW, SOURCE, POLICY), 80)
        for source, review in [
            (SOURCE, {**REVIEW, "excerpt": "없는 근거로 작성한 허위 통계 문구입니다"}),
            ({**SOURCE, "url": "https://mods.go.kr.example.com/test"}, REVIEW),
            (SOURCE, {**REVIEW, "comparison": {**REVIEW["comparison"], "measure": "unknown"}}),
            (SOURCE, {**REVIEW, "ratings": {**REVIEW["ratings"], "audience": 26}}),
        ]:
            with self.assertRaises(ValueError):
                score_review(review, source, POLICY)
        self.assertNotEqual(topic_key(SOURCE, REVIEW), topic_key(SOURCE, {
            **REVIEW, "comparison": {**REVIEW["comparison"], "metric": "저축액"}}))

    def test_draft_gate_and_title_thumbnail(self):
        settings = plan([], POLICY)
        self.assertEqual(validate_draft(DRAFT, [SOURCE], REVIEW, settings, POLICY)["score"], 80)
        low = {**REVIEW, "ratings": {**REVIEW["ratings"], "self_comparison": 10}}
        with self.assertRaisesRegex(ValueError, "70점"):
            validate_draft(DRAFT, [SOURCE], low, settings, POLICY)
        for post in [
            {**DRAFT, "title": "자산 얼마일까?"},
            {**DRAFT, "thumbnail": DRAFT["title"]},
            {**DRAFT, "thumbnail": "자산"},
            {**DRAFT, "homefeed": {**DRAFT["homefeed"], "opening_criterion": "없는 기준"}}
        ]:
            with self.assertRaises(ValueError):
                validate_draft(post, [SOURCE], REVIEW, settings, POLICY)

    def test_topics_reject_low_and_prior_same_metric(self):
        case = {**REVIEW, "money_event": "가상 비교", "conditions": "가상 조건",
                "audience": "가상 독자", "why_now": "가상 계기", "reader_question": "가상 질문",
                "author_contribution": "가상 기준"}
        research = {"sources": [SOURCE]}
        with patch("economicissue.topics.complete", return_value={"post": {"cases": [
                {**case, "ratings": {**case["ratings"], "self_comparison": 10}}]}}):
            self.assertEqual(make_choices(research, POLICY, ".", 2)["candidates"], [])
        with patch("economicissue.topics.complete", return_value={"post": {"cases": [case]}}):
            self.assertEqual(make_choices(research, POLICY, ".", 2,
                                          {"used_topic_keys": [topic_key(SOURCE, REVIEW)]})["candidates"], [])

    def test_title_and_thumbnail_plan(self):
        posts = []
        for _ in range(10):
            posts.append({"slot": "economic_issue", "title": "비교 글", "thumbnail_style": thumbnail_next(posts, POLICY)})
        self.assertEqual({s: sum(p["thumbnail_style"] == s for p in posts) for s in ("number", "photo", "keyword")},
                         {"number": 5, "photo": 3, "keyword": 2})
        self.assertFalse(allowed_question(posts[:3], POLICY))
        self.assertTrue(allowed_question(posts[:4], POLICY))
        posts[0]["title"] = "얼마일까?"
        self.assertFalse(allowed_question(posts[:4], POLICY))

    def test_actual_ledger_late_and_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite3")
            at = datetime.now(KST) - timedelta(days=8)
            row = {"url": "https://blog.naver.com/zeuseric/123", "title": "테스트 비교",
                   "slot": "economic_issue", "topic_family": "자산", "published_at": at.isoformat(),
                   "thumbnail_style": "number", "title_type": "비교형", "evidence": "가상 테스트",
                   "direct_experience": True, "experience_confirmation": "가상 테스트",
                   "official_comparison": True, "topic_key": "fixture"}
            with self.assertRaisesRegex(ValueError, "근거"):
                ledger.register({**row, "evidence": ""}, POLICY)
            ledger.register(row, POLICY)
            ledger.register({**row, "url": "https://m.blog.naver.com/zeuseric/123"}, POLICY)
            self.assertEqual(len(ledger.posts()), 1)
            with self.assertRaises(ValueError):
                ledger.register({**row, "url": "https://blog.naver.com/zeuseric"}, POLICY)
            def metric(hours, actual, views):
                return {"url": row["url"], "window_hours": hours,
                        "observed_at": (at + timedelta(hours=actual)).isoformat(),
                        "views": views, "traffic": None, "evidence": "가상 테스트"}
            ledger.observe(metric(24, 24, 0), POLICY)
            ledger.observe(metric(72, 72, None), POLICY)
            ledger.observe(metric(168, 180, 42), POLICY)
            with self.assertRaises(ValueError):
                ledger.observe(metric(24, 30, 99), POLICY)
            res = weekly_review(ledger.posts(), ledger.observations(), POLICY, at.date())
            self.assertEqual(res["windows"]["24"]["groups"]["slot"]["economic_issue"]["median"], 0)
            self.assertEqual(res["windows"]["72"]["observed"], 0)
            self.assertEqual(res["windows"]["168"]["late_observations"], 1)
            self.assertEqual(plan(ledger.posts(), POLICY)["used_topic_keys"], ["fixture"])

    def test_redev_schema_and_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "complexes").mkdir()
            def dump(path, value):
                path.write_text(json.dumps({"schema_version": 1, **value}), encoding="utf-8")
            dump(base / "index.json", {"complexes": [{"complex_id": "x"}], "updated_at": "test"})
            dump(base / "complexes/x.json", {"complex_id": "x", "name": "테스트 단지",
                "facts": [{"fact_id": "f", "source_ids": ["s"]}],
                "sources": {"s": {"url": SOURCE["url"]}},
                "search_post": {"status": "missing", "url": None}})
            dump(base / "homefeed-candidates.json", {"candidates": [{"candidate_id": "c",
                "topic": "분담금 테스트", "required_checks": ["test"], "status": "needs_revalidation",
                "fact_refs": [{"complex_id": "x", "fact_id": "f"}]}]})
            self.assertEqual(read_candidates(base)[0]["status"], "needs_revalidation")
            review = {"checks": "테스트 점검", "facts": [{"complex_id": "x", "fact_id": "f", "source_id": "s1",
                        "excerpt": EXCERPT, "conclusion": "가상 확인"}],
                        "related_posts": []}
            with self.assertRaisesRegex(ValueError, "발행 글"):
                prepare_context(base, "c", review, [SOURCE], POLICY)
            review["related_posts"] = [{"complex_id": "x", "name": "테스트 단지",
                                       "url": "https://blog.naver.com/zeuseric/123", "verification": "테스트"}]
            self.assertEqual(prepare_context(base, "c", review, [SOURCE], POLICY)["candidate_id"], "c")
            with self.assertRaises(ValueError):
                prepare_context(base, "c", {**review, "facts": []}, [SOURCE], POLICY)


if __name__ == "__main__":
    unittest.main()
