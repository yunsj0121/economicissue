# 홈판 운영 및 검증 절차 (2026-12-12)

목표는 방문자 성장 실험이며, 네이버 추천 노출을 보장하거나 조회수를 예측하는 기능이 아니다. 재건축 검색형 1편(별도 저장소), 재건축 홈판형 1편, 경제 이슈 홈판형 1편을 하루 운영 슬롯으로 둔다. 생성·검수·전달·실제 발행·성과 측정을 각각 구분한다.

## 1. 매일 준비

`python -m economicissue.cli homefeed-plan`으로 한국 시간 기준 미발행 슬롯, 최근 홈판형 최대 20편의 질문형 허용 여부, 부족한 대표 이미지 유형, 주간 직접 경험·공식 비교 소재 목표를 확인한다. 다른 채팅에서 발행한 글도 실제 URL로 원장에 입력한다. 빈 원장은 블로그 전체의 실제 발행 기록이 없다는 뜻이 아니다. 최초에는 최근 홈판형 실제 발행 이력을 확인하여 입력한다.

- 경제 이슈: 연령별 자산·연봉 분포·저축·연금 수령액을 먼저 탐색한다. 공식 기관 도메인 우선, 출처별 검색 결과·실제 원문·발표/조사 기준일 확인. 직접 수집 및 공식 사이트 검색을 사용한다. 네이버 검색 API 키가 없으면 직접 소스와 확인한 공식 원문 `--url`을 사용한다. KOSIS API 통계는 실제 발급된 시리즈 설정·키가 있는 경우만 추가한다. 연례 보고서의 최신 공개판은 450일 탐색 한도(설정 가능), 뉴스·커뮤니티는 7일. 새 판본이 없는지 실제 확인했다면 이유를 기록하고 확인 불가이면 명시한다.
- 평가는 자기 비교 30 / 독자층 적합 25 / 호기심 20 / 작성자 관점 15 / 시의성 10의 합계. 배점 범위와 실제 발췌를 코드에서 검증하고 70 미만을 제외한다. 공식 비교가 우선이고 점수 순으로 제안한다. 원문 하나에서 서로 다른 지표·집단·조건은 다른 소재가 될 수 있으나 같은 비교 반복은 금지한다. 수치의 실제 일치 및 평가 판단은 출처를 읽은 에이전트가 검수한다.
- 제목 후보 10개에는 질문형 최대 2개(발행 한도에 걸리면 0개). 실제 제목은 최근 홈판형 최대 20편 중 20% 이하. 숫자와 상황을 제공하되 핵심 답을 남기고 중요한 조건을 숨기지 않는다.
- 주간 홈판형 14편 중 실제 경험 3편 이상, 경제 이슈 7편 중 공식 비교 4편 이상을 초기 운영 목표로 둔다. 확인된 직접 경험이 없다면 인터뷰하고 부족분을 표시한다. 목표를 맞추려고 경험이나 출처를 창작하지 않는다.

## 2. 재건축 DB 연동

생산자 `yunsj0121/naver-blog-seo-writer`의 main에서 동일 커밋의 `data/redev/index.json`, `homefeed-candidates.json`, `complexes/*.json`을 읽기 전용으로 확보한다(미병합 브랜치는 명시적 테스트에만 사용). DB schema_version 1의 fact_refs·source_ids·search_post를 해석한다. DB 파일은 이 저장소로 복제하거나 단지 검색형 형식을 수정하지 않는다.

```sh
python -m economicissue.cli redev-topics --redev-data /path/to/naver-blog-seo-writer/data/redev
python -m economicissue.cli prepare --redev-data /path/to/naver-blog-seo-writer/data/redev \
  --redev-candidate <ID> --redev-review redev-review.json \
  --url <실제_공식_원문_URL> --assessment assessment.json --author-notes author-notes.txt
python -m economicissue.cli build --draft output/manual-draft.json
```

먼저 `prepare --url ...`로 실제 원문의 ID와 발췌를 확인한 후 평가 및 재검증 파일을 작성한다. 분담금·전세/이주 비용·신축과 재건축 등 실제 선택에 연결한다. 추정값/시나리오는 확정액으로 표기하지 않는다. 원문을 읽고 후보의 required_checks와 각 참조 fact를 최신 자료로 대조한다. 아래는 구조 설명이며 실제 값을 넣어야 한다.

```json
{
  "checks": "후보의 required_checks를 확인한 기록과 최신 시점",
  "facts": [{"complex_id":"실제 ID","fact_id":"실제 ID","source_id":"s1",
             "excerpt":"실제 원문의 연속 구절 12자 이상","conclusion":"확정/추정/미확인 확인 결과"}],
  "related_posts": [{"complex_id":"실제 ID","name":"단지명","url":"실제 zeuseric 발행 글 URL",
                     "verification":"작성자·단지명·공개 발행 글 링크 확인 기록"}]
}
```

검색형 링크 없거나 원문 재검증 실패 시 해당 후보는 준비 상태로 유지하고 다른 후보를 고른다. 관련 글은 복사 원고 끝의 해시태그 앞에 연결된다. 실제 공개된 글에 링크가 정확히 연결되는지 발행 전 확인한다.

## 3. 원고 제작과 점수 게이트

자동: `topics --topic-count 5` → 사용자 제목 선택 → `draft --candidate N --author-notes author-notes.txt`.
수동: `prepare --url URL` → 평가·원고 작성 → `prepare --url URL --assessment assessment.json` → `build --draft ...`. 수동 원고에도 자동과 동일한 점수/제목/첫 문단/대표 이미지 검사를 적용한다. 예시 평가 구조(실제 값이 아님):

```json
{
  "root_source_id":"s1",
  "excerpt":"확인한 공식 원문 또는 사연의 연속된 실제 구절",
  "ratings":{"self_comparison":25,"audience":20,"curiosity":17,"author_value":12,"timeliness":8},
  "reason":"각 배점의 근거 및 독자 상황",
  "comparison":{"metric":"비교하는 공식 지표","measure":"median","population":"조사 모집단",
                "period":"기준 기간","unit":"단위","groups":"비교 집단","latest_check":"최신 공개판 확인 기록"}
}
```

비공식 사연의 `comparison`은 null. 통계 measure: mean / median / mean_vs_median / distribution / rate / total / other. 원고 JSON의 `homefeed.opening_criterion`에 첫 문단 실제 기준 문장, `homefeed.thumbnail_style`에 number/photo/keyword를 지정한다. 숫자형 50%·사진형 30%·핵심어형 20%의 최근 실적 기반 추천을 먼저 사용하며 제작 변경 시 실제 선택 이유를 기록한다. 숫자형은 원문으로 검증한 숫자를 넣고, 사진형은 자연스러운 사진 중심(생성 이미지와 실제 증거 분리), 핵심어형은 짧은 키워드. 제목 전체 반복 금지. 보고서의 첫 문단은 기준 예고이며 그 뒤 보고서 분석 → 대응 실제 원문 PNG → 내 생각 순서를 보존한다. 기존 이미지 첨부 검증은 그대로 적용한다.

## 4. 실제 발행과 성과 기록

원장 기본값 `state/homefeed.sqlite3`은 Git 제외 대상. `--ledger`로 별도 경로 지정 가능. 각 실행 환경에서 같은 비공개 DB 파일을 사용한다. 채팅/실행 환경 변경 전 DB를 비공개 Library 등에 저장하고 다음 세션에서 복원한다. 자동 네이버 로그인·통계 수집·예약 발행은 하지 않는다. 사용자가 실제 관리자 통계 또는 발행 기록을 제공할 때만 기록한다. 공개 게시물 URL 형태 확인은 접속/발행 확인을 대신하지 않는다.

```sh
python -m economicissue.cli record-publication --record publication.json --bundle output/<완성_폴더>
python -m economicissue.cli record-publication --record search-publication.json
python -m economicissue.cli record-metrics --record metrics.json
python -m economicissue.cli weekly-review --week-end YYYY-MM-DD
```

발행 기록 필드: `url`(실제 zeuseric 게시물), `title`, `published_at`(ISO 8601 +09:00), `slot`(redev_search/redev_homefeed/economic_issue), `topic_family`, `evidence`(발행 확인 근거), 홈판형은 `title_type`·`thumbnail_style`, `official_comparison`(true/false), `direct_experience`(true/false), 경험이면 `experience_confirmation`, 해당 시 `topic_key`·`redev_candidate_id`. --bundle은 제작 메타데이터 일부를 가져오지만 실제 발행 사실은 별도로 확인한다. 검색형 글은 대표 이미지/제목 유형 의무 없음.

관측 기록 필드: `url`, `window_hours`(24/72/168), `observed_at`(실제 관측 시각 +09:00), `views`(정수 또는 null), `traffic`(null 또는 `{"unit":"count","values":{"네이버 홈피드":확인한 수}}` / percent), `evidence`(실제 관리자 통계 위치·확인 근거). 관리자 화면에 보이는 실제 유입 분류 명칭과 해당 게시물 기준 값만 기록한다. 일 방문자수와 게시물 조회수는 다른 지표다. 미확인은 null, 실제 0은 0. 허용 오차 ±3시간(설정 가능); 늦은 관측도 저장하되 같은 시각 비교에서 제외. 더 정확한 기록을 늦은 기록으로 덮지 않는다.

매주 최근 발행 코호트의 슬롯·질문형·대표 이미지·직접 경험 목표, 관측별 표본수·중앙값·평균·상위 20%와 유입 경로를 확인한다. 168시간이 지나지 않은 값은 pending으로 분리하고 일주일 후 동일 코호트를 재리뷰한다. 작은 표본의 우연을 인과로 단정하거나 조회수만으로 미노출을 추정하지 않는다. 상위 소재/제목/대표 이미지 중 한 가지 변수를 다음 주 실험에서 확대하고 결과를 비교한다.
