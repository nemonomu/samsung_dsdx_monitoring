# Layer 2 · Layer 3 로딩 성능 최적화 및 데이터 분리 계획

작성일: 2026-11-30 · 근거: 코드 정적 분석 (DB 접속·EXPLAIN·실측 없음)

## 0. 공통 진단 — 왜 느린가

| 원인 | 위치 | 영향 |
|---|---|---|
| 요청마다 RDS 새 연결 (풀 없음, `CONN_MAX_AGE` 없음) | `apps/common/db.py:28-58` | 모든 API·페이지 렌더에 연결 비용 |
| 날짜·계정 필터가 전부 **함수식** (`DATE(col::timestamp)`, `LEFT(TRIM(CAST(..)),10)`, `LOWER(TRIM(account_name))`, CASE) | L2·L3 전반, `apps/common/source_dates.py`, `sea_layer2.py`, `costco_layer2.py` | 인덱스 불가 → 하루치 조회가 **테이블 누적 전체 스캔**. 데이터 3배면 모든 쿼리 3배 |
| 원천 행을 `SELECT source.*` + `fetchall()` 후 Python에서 규칙 평가 | L2 seg/sem/sea/siel, L3 cross_field 전 법인 | 전송량·메모리·CPU가 행 수에 선형 |
| 캐시 TTL 60초 + 모든 비-GET 요청 시 **전체 무효화**, 60초 넘는 계산은 저장 안 됨 | `apps/common/monitoring_cache.py:23,91,190` | 느릴수록 캐시가 안 쌓이는 역효과. 검수 작업 중 적중률 거의 0 |
| 대시보드 API가 모든 하위 검사를 한 요청에서 **동기 직렬** 재계산 | L2 `dashboard/services.py:get_layer_stats`, L3 `dashboard/api.py:68-907` | 응답시간 = 모든 법인·검사 합 |
| 프런트 순차 `await` 루프 | L2 `dashboard.js:443`, L3 `field-missing.js:95` | 대기시간 합산 |

**3배가 되면 먼저 깨지는 곳:** L2 TV 형식 검증(OFFSET 페이징으로 약 9배), L3 크로스필드 `SELECT source.*`, L3 시계열 규칙의 12초 타임아웃(에러는 캐시 안 됨 → 매번 재시도).

---

## 1. Layer 2 계획

### 1단계 — 빠른 수정 (코드 국소, 위험 낮음)
| # | 작업 | 파일 | 기대 효과 |
|---|---|---|---|
| L2-1 | TV/HHP 형식 검증의 `LIMIT/OFFSET` 청크를 keyset(`id > last_id`) 또는 named cursor 스트리밍으로 교체 | `format_validation/services.py:3195-3365` | O(N²) → O(N). 3배 시 9배 악화 방지 |
| L2-2 | `SELECT DISTINCT item FROM tv_item_mst` 결과를 프로세스/파일 캐시 | `format_validation/services.py:~3174`, `null_validation/services.py:1401,2376` | 요청마다 마스터 전체 읽기 제거 |
| L2-3 | SEG `append_null_stats`의 `_load_normal_reviews`를 리테일러 루프 밖으로 이동 (format은 이미 밖) | `seg_validation.py:531` | N+1 제거 |
| L2-4 | 신정책 NULL 경로(SEA/SIEL)에 TSE의 "NULL 건수 0이면 행 로드 생략" 가드 적용 | `null_validation/services.py:2579-2610` (참고: `1650-1760`) | 대부분 리테일러에서 행 로드 생략 |
| L2-5 | 중복 검증 카드: 행 fetch 후 Python 그룹화 → SQL `GROUP BY … HAVING COUNT(*)>1`로 개수만 | `anomaly_validation/services.py:198-257, 394-556, 842-888` | 카드용 전송량 거의 0 |
| L2-6 | 구형 NULL 경로의 corrections 서브쿼리(소스 재스캔)를 한 번 읽고 Python 분배 | `null_validation/services.py:2561-2590` | 소스 스캔 절반 |
| L2-7 | 프런트: 사이드바 stats 순차 루프 → `Promise.all` (서버 부하 확인 후, 동시성 제한) | `dashboard.js:443-458` | 섹션 진입 대기 1/3 |
| L2-8 | `section` 없는 구형 호출 제거 | `format_validation.js:414`, `index.js:136` | 한 요청 3섹션 직렬 계산 제거 |

### 2단계 — 구조 개선
| # | 작업 | 내용 |
|---|---|---|
| L2-9 | `SELECT source.*` → 필요한 컬럼만 | `seg_validation.py:139-151`, `sem_validation.py:243-264` |
| L2-10 | 같은 (테이블, 날짜, 리테일러) 원천 행을 null/format/duplicate가 공유 | 요청 내 메모 + `monitoring_cached_value` 단기 캐시 |
| L2-11 | `get_format_stats`의 스코프 리테일러 재계산(`_get_format_detail_raw` 2차 호출) 제거, 1차 결과 재사용 | `format_validation/services.py:3490-3512` |
| L2-12 | 하위 결과 캐시: `(section, category, date)` 단위로 `monitoring_cached_value` 저장 후 조합 → `table=` 호출 결과를 사이드바가 재사용 | `dashboard/services.py` |
| L2-13 | 상세 API(`null-detail`, `format-detail`, `detail`) **서버 페이지네이션** + 서버 필터. 클라이언트 `allData` 보관 제거 | `null_validation.js:398`, `index.js:470`, `layer2-common.js:1636-1700` |
| L2-14 | `format-review.js:117-125`의 `<details>` 내부 레코드를 펼칠 때 렌더 | DOM 수만 개 생성 방지 |

---

## 2. Layer 3 계획

### 1단계 — 빠른 수정
| # | 작업 | 파일 | 기대 효과 |
|---|---|---|---|
| L3-1 | `loadAllRetailersMissing` 순차 루프 → 병렬(동시성 3~4) 또는 **리테일러 일괄 요약 API** 신설 (배지에 필요한 건 `total_missing_cases`뿐) | `field-missing.js:95-100`, `field_missing/api.py` | 대시보드 진입 대기 = 합 → 최대값 |
| L3-2 | field-missing 4개, `cross-field-detail`, `category-spec-detail`, `time-series-detail`에 `@cached_monitoring_stats` 적용 | `field_missing/api.py`, `cross_field/api.py` 등 | 반복 조회 즉시 응답 |
| L3-3 | 사이드바용 규칙 로드(`load_timeseries_rules`, `load_crossfield_rules`, `load_category_rules`) 메모리 캐시 | `common/context.py:35-75`, `dashboard/services.py:93-125` | 페이지 TTFB에서 RDS 왕복 제거 |
| L3-4 | 카테고리 특성: `fetchall()`+`len()` → `SELECT COUNT(*) FROM (q)` | `dashboard/services.py:366-370`, `category_spec/services.py:102-113` | 이상 행 전송 제거 |
| L3-5 | `get_non_product_set`의 `(item=%s AND account=%s) OR …` → `VALUES` 조인 / `unnest(%s::text[], %s::text[])` | `dashboard/services.py:214-222` | 파라미터 폭증 방지 |
| L3-6 | TV 필드누락: 누락 컬럼마다 도는 COUNT(N+1)를 한 쿼리로 | `field_missing/services.py:182-189` | 컬럼 수만큼 쿼리 감소 |
| L3-7 | 프런트 중복 호출 제거 (`field-missing/` 요약 재호출 `232/351/1182`, `field-missing-detail-all` 3회), 날짜 변경 시에만 캐시 비우기 | `field-missing.js`, `common.js:478` | 불필요 요청 제거 |
| L3-8 | 시계열 상세: 같은 stored query 2회 실행 → 1회 | `time_series/services.py:17-86` | 상세 응답 절반 |

### 2단계 — 구조 개선
| # | 작업 | 내용 |
|---|---|---|
| L3-9 | `/api/stats/?section=cross_field`를 법인별 하위 섹션으로 분할 (TV / SEA / SEUK / … / Sentiment / market) 후 프런트에서 병렬 요청·점진 렌더 | `dashboard/api.py:68-907` 단일 거대 함수 분해 |
| L3-10 | 크로스필드 규칙을 가능한 만큼 SQL 집계(`COUNT(*) FILTER (WHERE …)`)로 내리고, 행은 상세에서만 조회 | `cross_field/*_services.py` (`sea:632,663`, `seuk:301,327`, `seib:204`, `siel:651,712`, `tse:411`) |
| L3-11 | 상세(`get_*_rule_detail`)가 전체 규칙을 재계산하지 않고 해당 규칙만 계산 | `sea_services.py:1088-1100` 등 |
| L3-12 | 상세 API 서버 페이지네이션 (현재 L3 JS에 `page`/`page_size` 사용 0건) | `cross-field.js:829`, `common.js:1409,1442`, `field-missing.js` |
| L3-13 | 시계열 규칙 쿼리 실측(EXPLAIN) 후 느린 규칙부터 재작성. 타임아웃 결과도 짧게 캐시(부정 캐시) | `dashboard/api.py:44-160` |

---

## 3. 데이터 분리 · 인프라 (3배 대비, L2/L3 공통)

### 3-1. DB 접근 기반 (선행)
1. **커넥션 풀**: `get_dx_connection`을 psycopg2 `ThreadedConnectionPool` 또는 RDS 앞 pgbouncer로. 한 곳(`apps/common/db.py`)만 바꾸면 전체 적용.
2. **`statement_timeout`**: L2/L3에도 `SET LOCAL statement_timeout` 일괄 지정 (현재 L1에만 있음).
3. 운영 서버 확인: gunicorn 워커 수·timeout, `MONITORING_CACHE_DIR` 위치.

### 3-2. 인덱스와 sargable 쿼리 (가장 효과 큼, 코드 변경 적음)
1. 운영 DB에서 원천 테이블(`dx_<법인>.dx_<법인>_<제품>_retail_com`, `tv_retail_com`, `monitoring_corrections`)의 **현재 인덱스·행 수·날짜 컬럼 타입** 확인 — 레포에 DDL이 없어 확인 불가였음. 크롤러 팀과 DDL 권한 협의 필요.
2. 쿼리 쪽: `DATE(col::timestamp) = %s` → `col >= %s AND col < %s + 1` 범위 조건으로 변경. 단, 프로젝트 규칙상 **수집일은 원본 기록 날짜 기준**(`source_date_sql`)이므로, 텍스트 앞 10자리를 쓰는 현재 의미를 유지하는지 테스트로 고정한 뒤 바꾼다.
3. 범위 조건이 불가능한 곳은 표현식 인덱스: `(LEFT(BTRIM(crawl_strdatetime),10))`, `(LOWER(BTRIM(account_name)), batch_id)`. 
4. `monitoring_corrections (table_name, crawl_date, correction_type, status)` 인덱스.

### 3-3. 사전 계산 요약 테이블 (데이터 분리의 핵심)
Layer 1의 `refresh_collection_statistics` + systemd timer(15분) + `CollectionDailySnapshot` + lease 패턴을 그대로 복제한다 (`scripts/deploy_monitoring.py:28-63`, `dx_layer1/collection_statistics/collector.py`).

- 신규 모델 예: `Layer2DailySummary`, `Layer3DailySummary`
  - 키: `(inspection_date, country, product, retailer, section, check_key)`
  - 값: total / null·위반·중복·이상 건수 / 리비전 digest / computed_at
- 신규 커맨드: `refresh_layer2_summary`, `refresh_layer3_summary` (최근 N일만, lease로 중복 실행 방지)
- 화면(`/api/stats/`)은 **요약 테이블만 읽음** → 원천 조회는 상세 클릭 시에만.
- 무효화: 정정(`monitoring_corrections` 쓰기)·셀 수정 시 해당 `(date, retailer, section)` 키만 재계산 → 전체 generation 무효화 폐지.
- 신선도: Layer 1의 리비전 해시(`collection_revisions.py:20-56`) 방식으로 원천 변경 여부만 가볍게 확인 → 바뀐 범위만 재계산.
- 도입은 `DX_COLUMN_HISTORY_REUSE_SCOPES`처럼 **opt-in 스코프 + 원천 조회 폴백**으로 법인별 단계 적용.

### 3-4. Hot/Cold 분리 (3배 이후)
- 원천 테이블 날짜 범위 파티셔닝(월 단위) 또는 최근 N일(예: 35일 — L1 29일 + 여유) hot 테이블 분리. 원천이 크롤러 소유이므로 크롤러 팀 협의 사항.
- 필요 시 읽기 복제본: `get_dx_connection`에 read-replica 라우팅 (쓰기·정정 직후 읽기는 primary).

---

## 4. 실행 순서 제안

| 순서 | 묶음 | 이유 |
|---|---|---|
| 0 | **측정 기준 만들기**: `layer1-local-lab`처럼 L2/L3 주요 API 응답시간 A/B 측정 + 운영 DB 인덱스·EXPLAIN 확인 | 개선 효과 검증과 우선순위 확정 |
| 1 | 커넥션 풀 + L2-1~L2-8 + L3-1~L3-8 | 국소 수정, 즉시 체감 |
| 2 | 인덱스/범위 조건 (3-2) | 3배 증가 대비 핵심, DB 협의 필요 |
| 3 | 요약 테이블 + 배치 (3-3), 대시보드 API 분할 (L3-9) | 로딩을 원천 데이터 크기와 분리 |
| 4 | 상세 서버 페이지네이션 (L2-13, L3-12), SQL 집계 전환 (L3-10) | 상세 화면 3배 대비 |
| 5 | 파티셔닝 / 복제본 (3-4) | 3배 도달 시점에 |

## 5. Layer 1 추가 여지

근거: `layer1-local-lab/첫-진입-전체-관찰.md` (2026-11-27, 이더넷, 1회 관찰). 데일리 9개는 약 7.7초에 뜨지만 **컬럼 요약은 32~47초**라서, 남은 여지는 대부분 컬럼 요약에 있다.

| # | 작업 | 위치 | 근거 |
|---|---|---|---|
| L1-1 | 무효화가 검증된 범위만 `DX_COLUMN_HISTORY_REUSE_SCOPES`에 등록 | `config/settings.py`, `column_statistics/overview.py` | 유효한 28일 이력이 있으면 대상일 1일을 읽는다. 크롤러의 과거 행 UPDATE·늦은 적재와 DB 직접 정정·삭제는 현재 무효화를 거치지 않아, 이력 집계의 유효 기간인 20분 동안 이전 기준값을 사용할 수 있다. |
| L1-2 | 대시보드 추가 변경 대상 없음 | `dashboard.js`, `column-statistics.js` | 현재 대시보드는 데일리 통계 응답을 기다리기 전에 컬럼 요약을 시작한다. 컬럼 통계 상세의 `ready` 대기는 중복 조회와 이전 날짜의 요청을 줄이기 위해 유지한다. |
| L1-3 | 기존 15분 배치의 국가별 준비 집계를 활용하고 동시 요청 수는 부하를 측정해 결정 | `column-alert-summary.js`, `refresh_collection_issues` | 준비 집계를 사용해도 대시보드의 `record_issues=True`를 유지해 D-DAY 이슈를 기록하고 복구를 갱신한다. 이 책임을 배치로 옮기려면 대상일 처리와 기록 지연을 먼저 검증한다. |
| L1-4 | 커넥션 풀 | `apps/common/db.py` | 콜드 측정에서 작업자 연결에 각 4.5초 (VPN 영향 포함) |
| L1-5 | 활성 스케줄 조회 캐시 확인 | `dashboard/services.py:_get_active_services` | 콜드 프로세스에서 5.7초 |

## 6. 아메리카(SEA·SEM·SEDA) 분리 시 참고

- 원천 테이블은 이미 법인별로 분리되어 있다: SEA `public.tv/ref/ldy_retail_com`, SEM `dx_sem.*`, SEDA `dx_seda.*`. 따라서 분리의 효과는 **연산·캐시·배치·화면 범위의 격리**이고, 쿼리 자체가 빨라지지는 않는다. SEA는 가장 느린 법인 중 하나이므로 0~3단계 최적화는 따로 필요하다.
- 법인 문자열을 섞어 쓰는 파일이 28개, 아메리카 전용 파일이 34개다. 저장소를 복제하면 공통 로직이 갈라지므로, 같은 코드베이스에서 `region` 범위를 두는 방식을 권장한다.
  1. `REGIONS = {'americas': ('SEA','SEM','SEDA'), ...}`를 공통 상수로 두고, L1~L3 대시보드·사이드바·배치가 region 범위만 계산
  2. 캐시 키와 무효화 단위에 region 포함 → 아메리카 정정이 다른 지역 캐시를 지우지 않음
  3. 필요 시 아메리카 전용 gunicorn 워커·배치 타이머(현지 수집 시각 기준) 분리
  4. 마지막으로 서버·DB 연결(읽기 복제본) 분리

## 7. 확인하지 못한 것
- 운영 원천 테이블의 실제 인덱스·파티션·행 수, 쿼리 실행계획
- gunicorn 워커 수와 타임아웃
- DB 저장 규칙(`monitoring_timeseries_rules.query`, `monitoring_validation_rules.query`)의 SQL 원문
- 각 API의 실제 응답 시간·payload 크기
