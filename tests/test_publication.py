import copy
import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from economicissue.cli import finish, main
from economicissue.formatting import format_post
from economicissue.quality import check_publication, publication_text
from economicissue.topics import choose, make_choices, recent
from economicissue.writer import validate, writing_rules
from economicissue.delivery import delivery_check
from economicissue.browser import assert_content, content_hash, inspect_page, launch
from economicissue.render import draw_image
from test_pipeline import fixture


def publication_fixture():
    post, sources = fixture()
    post['hashtags'] = ['#생활비' + str(i) for i in range(20)]
    post['paragraphs'] = [
        {'kind': 'fact', 'source_ids': ['s1'], 'text': '가계 지출은 같은 금액이어도 가구 구성과 주거 조건에 따라 부담이 달라집니다. 저축을 줄이기 전에 고정비와 비정기 지출을 함께 확인하는 것이 좋아요.'},
        {'kind': 'opinion', 'source_ids': [], 'text': '이번 달 지출만으로 평소 생활을 판단하기는 어려워요. 일 년 동안 드는 비용을 월별로 나누면 비교하기 편합니다.'},
        {'kind': 'opinion', 'source_ids': [], 'text': '가족과 함께 쓰는 돈은 목적과 분담 기준을 먼저 정해보세요. 소득 차이가 있다면 같은 금액보다 각자의 부담을 함께 살펴볼 수 있죠.'},
        {'kind': 'opinion', 'source_ids': [], 'text': '남는 돈의 사용 시기도 중요합니다. 가까운 시일에 필요한 돈과 오래 보관할 수 있는 돈을 구분해 보세요.'}]
    post['cards'] = [
        {'visual': 'table', 'title': '지출을 나누는 기준', 'text': '실제 통계가 아닌 지출 점검 기준입니다', 'source_ids': ['s1'], 'after': 1,
         'columns': ['항목', '확인할 내용'], 'rows': [['고정비', '매달 반복되는지'], ['비정기 지출', '언제 필요한지']]},
        {'visual': 'explanation', 'title': '가족과 합의할 것', 'text': '공동 지출의 목적과 분담 기준을 함께 정해요', 'source_ids': ['s1'], 'after': 3}]
    sources[0]['text'] = '지출은 고정비와 비정기 지출로 나누어 확인합니다. 공동 지출의 목적과 분담 기준을 정합니다. 10 20'
    policy = {'image_count': 3, 'duplicate_days': 45, 'capture': False, 'hashtag_count': 20,
              'blank_line_between_sentences': True, 'spread_images': True, 'mixed_visuals': True,
              'minimum_data_images': 1}
    return post, sources, policy


class PublicationTests(unittest.TestCase):
    def test_article_narration_is_rejected_without_rejecting_case_attribution(self):
        post, _, policy = publication_fixture()
        post = format_post(post, policy)
        for text in ('기사에서는 생활비를 소개했어요', '기사에 따르면 생활비가 늘었어요',
                     '기사 속 부부의 이야기예요', '보도에 따르면 생활비가 늘었어요'):
            post['paragraphs'][0]['text'] = text
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, '기사 전달 표현'):
                check_publication(post, policy)
        post['paragraphs'][0]['text'] = '익명 게시물의 글쓴이는 생활비로 250만 원을 쓴다고 설명했어요'
        check_publication(post, policy)

    def test_sentence_period_gate_always_applies_including_quotes(self):
        post, _, policy = publication_fixture()
        policy['blank_line_between_sentences'] = False
        post = format_post(post, policy)
        for text in ('비교한다.', '비교한다．', '비교한다。', '“비교한다.”',
                     '(비교한다。)', '비교한다. 다음도 확인한다', '비교한다.ETF도 본다', '비교한다...'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, '문장 끝 마침표'):
                post['paragraphs'][0]['text'] = text
                check_publication(post, policy)
        post['paragraphs'][0]['text'] = '2026. 12. 13 기준 연 3.5%다\nhttps://example.com/a.b?q=3.5'
        check_publication(post, policy)

    def test_homefeed_opening_criterion_is_normalized_with_body(self):
        post, _, policy = publication_fixture()
        post['paragraphs'][0]['text'] = '“자산을 먼저 비교한다。” 다음도 확인한다.'
        post['homefeed'] = {'opening_criterion': '“자산을 먼저 비교한다。”'}
        result = format_post(post, policy)
        self.assertEqual(result['homefeed']['opening_criterion'], '“자산을 먼저 비교한다”')
        self.assertEqual(result['paragraphs'][0]['text'], '“자산을 먼저 비교한다”\n\n다음도 확인한다')
        self.assertEqual(format_post(result, policy), result)

    def test_spacing_tags_count_and_failed_length(self):
        post, sources, policy = publication_fixture()
        post = format_post(post, policy)
        text = publication_text(post)
        policy['length'] = {'min': len(text), 'max': len(text), 'target': len(text)}
        self.assertIn('달라집니다\n\n저축', text)
        self.assertEqual(check_publication(post, policy)['characters_with_spaces'], len(text))
        validate(post, sources, 3, policy)
        broken = copy.deepcopy(post); broken['hashtags'][1] = broken['hashtags'][0]
        with self.assertRaisesRegex(ValueError, '해시태그'):
            validate(broken, sources, 3, policy)
        policy['length']['min'] = len(text) + 1
        with self.assertRaisesRegex(ValueError, '자로 수정'):
            validate(post, sources, 3, policy)
        self.assertEqual(format_post(post, policy), post)

    def test_evidence_and_table_numbers_must_exist(self):
        post, sources, _ = publication_fixture()
        post['cards'][0].update(columns=['항목', '금액'], rows=[['생활비', '10'], ['저축', '20']])
        validate(post, sources, 3)
        post['cards'][0]['rows'][0][1] = '100'
        with self.assertRaisesRegex(ValueError, '원문'):
            validate(post, sources, 3)
        post['cards'][0].update(visual='evidence', capture_id='invented')
        with self.assertRaisesRegex(ValueError, '캡처 영역'):
            validate(post, sources, 3)
        sources[0]['capture_candidates'] = [{'id': 'actual'}]
        post['cards'][0]['capture_id'] = 'actual'
        validate(post, sources, 3)

    def test_bundle_has_tags_last_preview_and_selection_lock(self):
        post, sources, policy = publication_fixture()
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                selection = {'title': post['title'], 'topic_key': post['topic_key']}
                brief = {'sources': sources, 'selection': selection}
                wrong = copy.deepcopy(post); wrong['title'] = '다른 제목'
                with self.assertRaisesRegex(ValueError, '선택한'):
                    finish({'post': wrong}, brief, policy, [])
                finish({'post': post}, brief, policy, [])
                folder = next(Path('output').iterdir())
                text = (folder / 'post.txt').read_text()
                self.assertEqual(text.splitlines()[-1], ' '.join(post['hashtags']))
                self.assertIn('자료 출처', text)
                self.assertNotIn('달라집니다.', text)
                self.assertIn('달라집니다\n\n저축', text)
                preview = (folder / 'preview.html').read_text()
                copied = preview.split('<code id="article">', 1)[1].split('</code>', 1)[0]
                self.assertNotIn('자료 출처', copied)
                self.assertTrue(copied.rstrip().endswith(' '.join(post['hashtags'])))
                self.assertLess(preview.index('<aside>'), preview.rindex('#생활비0'))
                markdown = (folder / 'copyable_post.md').read_text()
                article, links = markdown.split('\n```\n', 1)
                self.assertNotIn('자료 출처', article)
                self.assertTrue(article.rstrip().endswith(' '.join(post['hashtags'])))
                self.assertIn('](https://example.com/report)', links)
                self.assertEqual(json.loads((folder / 'review.json').read_text())['hashtag_count'], 20)
                review = json.loads((folder / 'image_review.json').read_text())
                self.assertEqual([s['type'] for s in review], ['text_layout', 'table', 'explanation'])
            finally:
                os.chdir(old)

    def test_material_changes_and_stale_choices_are_rejected(self):
        now = datetime.now(timezone.utc)
        excerpt = '배우자가 생활비를 절반씩 내자고 했다'
        source = {'id': 'r1', 'url': 'https://example.com/a', 'title': '생활비 사연', 'text': excerpt,
                  'published': (now - timedelta(days=1)).isoformat(), 'date_verified': True}
        research = {'sources': [source]}
        choices = [{'title': f'생활비 선택 {i}', 'angle': '비교 관점', 'root_source_id': 'r1',
                    'source_ids': ['r1'], 'audience': '공동 예산을 정하는 부부',
                    'reader_question': '생활비를 어떻게 나눌까?', 'thumbnail_idea': '생활비 절반씩'}
                   for i in range(10)]
        policy = {'title_candidate_count': 10, 'max_age_days': 7, 'source_limit': 4}
        case = {'root_source_id': 'r1', 'money_event': excerpt, 'excerpt': excerpt,
                'reader_question': '소득이 다른 부부의 생활비를 어떻게 나눌까?',
                'conditions': '생활비 절반 분담 제안', 'audience': '소득이 다른 부부',
                'why_now': '공동 예산을 정할 때', 'author_contribution': '분담 방식 비교'}
        with patch('economicissue.topics.complete', side_effect=[
            {'post': {'cases': [case]}}, {'post': {'candidates': choices}}
        ]):
            bundle = make_choices(research, policy, '.cache')
        selected, _ = choose(bundle, research, 3, policy)
        self.assertEqual(selected['title'], '생활비 선택 2')
        self.assertEqual(bundle['candidates'][0]['topic_key'], selected['topic_key'])
        altered = copy.deepcopy(research); altered['sources'][0]['text'] = '바뀐 내용'
        with self.assertRaisesRegex(ValueError, '묶음이 다릅니다'):
            choose(bundle, altered, 3, policy)
        self.assertFalse(recent({**source, 'date_verified': False}, 7, now))
        self.assertFalse(recent({**source, 'published': (now - timedelta(days=8)).isoformat()}, 7, now))
        self.assertFalse(recent({**source, 'published': (now + timedelta(days=1)).isoformat()}, 7, now))

    def test_topics_skip_titles_when_only_generic_statistics_are_available(self):
        source = {'id': 'r1', 'url': 'https://example.com/price', 'title': '올해 김장 비용',
                  'text': '배추 가격이 하락해 김장 재료비가 줄었다',
                  'published': datetime.now(timezone.utc).isoformat(), 'date_verified': True}
        policy = {'title_candidate_count': 10, 'max_age_days': 7, 'source_limit': 4}
        with patch('economicissue.topics.complete', return_value={'post': {'cases': []}}) as model:
            bundle = make_choices({'sources': [source]}, policy, '.cache', topic_count=5)
        self.assertEqual(bundle['candidates'], [])
        self.assertEqual(model.call_count, 1)

    def test_rent_angles_reach_draft_and_delivery_as_separate_reader_promises(self):
        excerpt = "첫 월급 200만 원 중 190만 원을 모았고 신혼집은 보증금 5천만 원에 월세 45만 원이었다"
        source = {"id": "s1", "url": "https://example.com/rent", "title": "월세 사례 테스트 자료",
                  "text": excerpt, "hash": "rent-fixture", "kind": "news",
                  "published": datetime.now(timezone.utc).isoformat(), "date_verified": True}
        case = {"root_source_id": "s1", "money_event": "사례 당사자의 저축과 월세 선택", "excerpt": excerpt,
                "conditions": "월급 200만 원, 저축 190만 원, 월세 45만 원",
                "audience": "첫 저축이나 신혼집을 준비하는 직장인", "why_now": "저축 계획이나 계약을 정할 때",
                "reader_question": "주거비를 감당하면서 목돈을 어떻게 남길까?",
                "author_contribution": "조건별 비용과 저축 여력을 비교"}
        angles = [
            ("월급 대부분을 저축하려면 무엇을 줄였을까?", "사례형", "첫 종잣돈을 모으는 직장인",
             "월급에서 생활비를 얼마나 남겼을까?", "월에 남긴 10만 원",
             "월급 200만 원에서 190만 원을 모으면 생활비로 10만 원이 남는다",
             "이 사례에서 가져올 기준은 고정비를 빼고도 저축을 이어갈 수 있는 금액이다"),
            ("월세로 투자할까 작은 집을 살까?", "선택형", "신혼집 계약을 앞둔 부부",
             "주거비를 내고도 매달 저축할 수 있을까?", "월세 45만 원",
             "사례 당사자의 신혼집 월세는 45만 원이었다",
             "원리금과 관리비를 내고도 저축과 비상자금이 남는지에 따라 선택이 달라진다"),
        ]
        choices = [{"title": title, "angle": angle, "audience": audience, "reader_question": question,
                    "thumbnail_idea": thumbnail, "root_source_id": "s1", "source_ids": ["s1"]}
                   for title, angle, audience, question, thumbnail, _, _ in angles]
        policy = {"image_count": 3, "duplicate_days": 45, "capture": False, "max_age_days": 7,
                  "title_candidate_count": 10}
        research = {"sources": [source]}
        with patch("economicissue.topics.complete", side_effect=[
                {"post": {"cases": [case]}}, {"post": {"candidates": choices}}]):
            bundle = make_choices(research, policy, ".cache")

        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                for number, (title, _, audience, question, thumbnail, opening, ending) in enumerate(angles, 1):
                    work = Path(tmp) / str(number)
                    work.mkdir()
                    os.chdir(work)
                    for name, value in (("policy", policy), ("choices", bundle), ("research", research)):
                        Path(f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
                    post, _ = fixture()
                    post.update(title=title, thumbnail=thumbnail,
                                topic_key=bundle["candidates"][number - 1]["topic_key"])
                    post["paragraphs"][0]["text"] = opening
                    post["paragraphs"][1]["text"] = ending
                    for card in post["cards"]:
                        card["source_ids"] = ["s1"]
                    args = ["economicissue", "draft", "--candidate", str(number),
                            "--candidates", "choices.json", "--research", "research.json"]
                    with patch("sys.argv", args), patch("economicissue.writer.complete",
                                                       return_value={"post": post}) as model:
                        main()
                    payload, prompt = model.call_args.args[:2]
                    self.assertEqual(payload["selected"]["audience"], audience)
                    self.assertEqual(payload["selected"]["reader_question"], question)
                    self.assertEqual(payload["selected"]["thumbnail_idea"], thumbnail)
                    self.assertIn("첫 3~5문장", prompt)
                    folder = next(path for path in Path("output").iterdir() if path.is_dir())
                    copy = (folder / "copyable_post.md").read_text()
                    self.assertIn(opening, copy)
                    self.assertIn(ending, copy)
                    self.assertEqual(json.loads((folder / "draft.json").read_text())["thumbnail"], thumbnail)
                    review = json.loads((folder / "review.json").read_text())
                    self.assertIn("별도 관찰 근거", review["narrative_review"]["note"])
                    self.assertEqual(review["narrative_review"]["status"], "missing_plan")
            finally:
                os.chdir(old)

    def test_draft_never_generates_without_selection(self):
        with patch('sys.argv', ['economicissue', 'draft']), patch('economicissue.cli.generate') as generate:
            with self.assertRaises(SystemExit):
                main()
            generate.assert_not_called()

    def test_report_intro_can_preview_decision_before_analysis_capture_and_opinion(self):
        from PIL import Image

        post, sources = fixture()
        sources[0].update(kind="report", text="설문에서 응답자가 적정하다고 답한 은퇴 부부 생활비는 월 341만 원이다")
        post.update(title="연금이 나오기 전 생활비를 얼마나 마련해야 할까?", thumbnail="연금 전 생활비")
        post["paragraphs"] = [
            {"kind": "context", "text": "퇴직일과 연금 개시일 사이의 생활비를 먼저 따져볼 필요가 있다",
             "source_ids": ["s1"]},
            {"kind": "fact", "text": sources[0]["text"], "source_ids": ["s1"]},
            {"kind": "opinion", "text": "매달 필요한 돈과 공백 기간을 함께 놓고 준비액을 판단하고 싶다",
             "source_ids": []},
        ]
        post["cards"][0].update(visual="evidence", after=2, text="은퇴 부부가 답한 적정 생활비")
        post["cards"][1].update(after=3)
        policy = {"image_count": 3, "duplicate_days": 45, "capture": True}
        self.assertIn("의견을 앞에 확정해 쓰지 않고", writing_rules(policy))
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                paths = [Path(tmp) / name for name in ("fixture-raw.png", "fixture-marked.png")]
                for path, color in zip(paths, ("white", "red")):
                    Image.new("RGB", (600, 300), color).save(path)
                spec = {"card": 2, "source_id": "s1", "rights": "테스트 픽스처",
                        "raw_png": str(paths[0]), "underlined_png": str(paths[1])}
                early_opinion = copy.deepcopy(post)
                early_opinion["paragraphs"][0]["kind"] = "opinion"
                with self.assertRaisesRegex(ValueError, "보고서 분석과 원문 캡처"):
                    finish({"post": early_opinion}, {"sources": sources}, policy, [spec])
                with self.assertRaisesRegex(ValueError, "보고서 원문 캡처 실패"):
                    finish({"post": post}, {"sources": sources}, policy,
                           [{**spec, "underlined_png": "missing.png"}])
                self.assertEqual(list(Path("output").iterdir()), [])
                finish({"post": post}, {"sources": sources}, policy, [spec])
                folder = next(Path("output").iterdir())
                copyable = (folder / "copyable_post.md").read_text()
                self.assertLess(copyable.index(post["paragraphs"][0]["text"]),
                                copyable.index(sources[0]["text"]))
                self.assertLess(copyable.index(sources[0]["text"]), copyable.index("02_body.png"))
                self.assertLess(copyable.index("02_body.png"), copyable.index(post["paragraphs"][2]["text"]))
                status = delivery_check(folder)
                self.assertEqual(status["reported_attached"], 0)
                self.assertTrue(all(item["file_status"] == "validated" for item in status["images"]))
            finally:
                os.chdir(old)

    def test_thumbnail_keeps_edges_of_evidence(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            background = Path(tmp) / 'evidence.png'
            evidence = Image.new('RGB', (800, 200), 'white')
            for x in range(50):
                for y in range(200):
                    evidence.putpixel((x, y), (255, 0, 0)); evidence.putpixel((799-x, y), (0, 0, 255))
            evidence.save(background)
            output = Path(tmp) / 'thumb.png'
            draw_image(output, '생활비\n어디서 늘었나', '', '설명용 테스트', True, background)
            with Image.open(output) as im:
                self.assertEqual(im.size, (1080, 1080))
                colors = set(im.getdata())
                self.assertIn((255, 0, 0), colors); self.assertIn((0, 0, 255), colors)

    def test_block_screens_are_not_evidence(self):
        for text in ['로그인이 필요합니다 ' * 100, '삭제된 게시물입니다 ' * 100, 'Access denied ' * 100]:
            with self.assertRaises(ValueError):
                assert_content(text)
        self.assertEqual(content_hash('핵심  내용\n입니다'), content_hash('핵심 내용 입니다'))

    def test_browser_reads_dynamic_article_and_actual_selectors(self):
        from playwright.sync_api import sync_playwright
        article = '<article id="story"><p>' + '가족 생활비를 함께 확인하고 저축 목표를 비교합니다. ' * 15 + '</p><p>' + '공동 지출의 목적과 분담을 정합니다. ' * 4 + '</p></article>'
        markup = '<meta property="article:published_time" content="2026-10-29T10:00:00+09:00"><h1>가계 지출</h1><main id="root"></main><script>document.querySelector("main").innerHTML=' + json.dumps(article) + '</script>'
        from economicissue.browser import guarded_context
        def fixture_context(browser, allowed):
            context = browser.new_context()
            context.route('https://example.com/**', lambda route: route.fulfill(body=markup, content_type='text/html; charset=utf-8'))
            return context
        with patch('economicissue.browser.guarded_context', fixture_context), patch('economicissue.sources.public_url'):
            data = inspect_page('https://example.com/article', {}, lambda url: True)
        self.assertTrue(data['browser_verified'])
        self.assertIn('가족 생활비', data['text'])
        self.assertEqual(data['published'], '2026-10-29T10:00:00+09:00')
        self.assertTrue(data['capture_candidates'])
        self.assertTrue(data['capture_candidates'][0]['selector'].startswith('#story'))


class FullDefaultPolicyTests(unittest.TestCase):
    def test_default_policy_bundle_and_portable_preview(self):
        from PIL import Image
        policy = json.loads(Path('policy.json').read_text())
        post = json.loads(Path('tests/fixtures/publication.json').read_text())
        source = {'id': 's1', 'title': '기능 검증용 가상 가계 점검 자료',
                  'url': 'https://example.com/test-fixture', 'hash': 'fixture', 'text': '실제 통계가 아닌 검증용 가상 예시입니다'}
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                post['homefeed'] = {'opening_criterion': '월세는 그대로인데 관리비가 늘었다면 생활비 계획부터 다시 보게 된다',
                                    'thumbnail_style': 'keyword'}
                assessment = {'root_source_id': 's1', 'excerpt': source['text'],
                              'ratings': policy['homefeed']['score_weights'], 'reason': '테스트 전용', 'comparison': None}
                finish({'post': post}, {'sources': [source], 'assessment': assessment}, policy, [])
                folder = next(Path('output').iterdir())
                manifest = json.loads((folder / 'manifest.json').read_text())
                self.assertEqual(len(manifest['images']), 5)
                review = json.loads((folder / 'review.json').read_text())
                self.assertTrue(1400 <= review['characters_with_spaces'] <= 1600)
                self.assertEqual(review['hashtag_count'], 20)
                with Image.open(folder / '01_thumbnail.png') as im:
                    self.assertEqual(im.size, (1080, 1080))
                page = (folder / 'preview.html').read_text()
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    browser = launch(p.chromium)
                    tab = browser.new_page(viewport={'width': 390, 'height': 844})
                    tab.route('https://example.com/preview', lambda route: route.fulfill(body=page, content_type='text/html; charset=utf-8'))
                    tab.goto('https://example.com/preview')
                    self.assertEqual(tab.locator('img').count(), 5)
                    self.assertLessEqual(tab.evaluate('document.documentElement.scrollWidth'), 390)
                    self.assertTrue(tab.locator('p').last.inner_text().startswith('#생활비'))
                    browser.close()
            finally:
                os.chdir(old)

    def test_real_capture_and_changed_content_rejection(self):
        from economicissue.render import capture_source
        from PIL import Image
        text = '가족 생활비를 함께 확인하고 저축 목표를 비교합니다. ' * 12
        markup = '<article style="width:650px;font:24px sans-serif"><p id="excerpt">' + text + '</p><p>' + '자료를 확인하는 단계입니다. ' * 20 + '</p></article>'
        def fixture_context(browser, allowed):
            context = browser.new_context(viewport={'width': 1000, 'height': 900})
            context.route('https://example.com/**', lambda route: route.fulfill(body=markup, content_type='text/html; charset=utf-8'))
            return context
        spec = {'card': 2, 'selector': '#excerpt', 'rights': '테스트용 자체 작성 자료',
                'text_hash': content_hash(text), 'highlights': ['가족 생활비를 함께 확인하고 저축 목표를 비교합니다. ' * 12]}
        with tempfile.TemporaryDirectory() as tmp, patch('economicissue.browser.guarded_context', fixture_context), \
             patch('economicissue.sources.Collector.allowed', return_value=True), patch('economicissue.sources.public_url'), \
             patch('economicissue.render.public_url'):
            path = Path(tmp) / 'capture.png'
            capture_source(spec, {'url': 'https://example.com/article'}, path)
            raw = Path(tmp) / 'raw-captures' / 'capture.png'
            self.assertTrue(raw.is_file())
            self.assertNotEqual(raw.read_bytes(), path.read_bytes())
            with Image.open(path) as im:
                self.assertTrue(any(p == (227, 38, 54) for p in im.convert('RGB').getdata()))
            with self.assertRaisesRegex(ValueError, '원문이 변경'):
                capture_source({**spec, 'text_hash': 'stale'}, {'url': 'https://example.com/article'}, path)


if __name__ == '__main__':
    unittest.main()
