# 운영 DB 및 서버 기준선

2026-12-02 KST에 읽기 전용으로 확인했다. 운영 배포본은 `deploy/dx-layer1-history-reuse`의 `3956eafbf3852925392cc1e5b48bba5cdca524f7`였다. 조회별 관측 시각이 달라 숫자는 단일 트랜잭션 스냅샷이 아니다.

## 원천 테이블

8개 법인의 운영 제품 원천 29개에서 COUNT(*) 합계 2,408,393행과 인덱스 62개를 확인했다. [테이블별 원본](db-inventory-20261202.json)에 날짜 컬럼 타입·인덱스명·키 컬럼·유효 여부를 담았다. PostgreSQL 카탈로그 pg_class, pg_index, pg_attribute를 대조했다.

| 법인 | 제품군 | 원천 | 행 수 | 수집 시각 컬럼 | 인덱스 수 |
|---|---|---|---:|---|---:|
| SEA | LDY | `public.ldy_retail_com` | 115,983 | `crawl_strdatetime` (character varying) | 4 |
| SEA | LDY_DRYER | `public.ldy_dryer_retail` | 46,278 | `crawl_datetime` (text) | 2 |
| SEA | REF | `public.ref_retail_com` | 168,717 | `crawl_strdatetime` (character varying) | 4 |
| SEA | TV | `public.tv_retail_com` | 498,390 | `crawl_datetime` (character varying) | 6 |
| SEDA | LDY | `dx_seda.dx_seda_ldy_retail_com` | 104,021 | `crawl_strdatetime` (text) | 1 |
| SEDA | REF | `dx_seda.dx_seda_ref_retail_com` | 104,137 | `crawl_strdatetime` (text) | 1 |
| SEDA | TV | `dx_seda.dx_seda_tv_retail_com` | 95,583 | `crawl_strdatetime` (text) | 1 |
| SEG | LDY | `dx_seg.dx_seg_ldy_retail_com` | 107,909 | `crawl_strdatetime` (text) | 1 |
| SEG | LDY_DRYER | `dx_seg.dx_seg_ldy_dryer_retail` | 32,122 | `crawl_datetime` (text) | 1 |
| SEG | REF | `dx_seg.dx_seg_ref_retail_com` | 156,707 | `crawl_strdatetime` (text) | 1 |
| SEG | TV | `dx_seg.dx_seg_tv_retail_com` | 159,686 | `crawl_strdatetime` (text) | 1 |
| SEIB | LDY | `dx_seib.dx_seib_ldy_retail_com` | 16,767 | `crawl_datetime` (text) | 2 |
| SEIB | LDY_DRYER | `dx_seib.dx_seib_ldy_dryer_retail_com` | 6,645 | `crawl_datetime` (text) | 2 |
| SEIB | REF | `dx_seib.dx_seib_ref_retail_com` | 16,421 | `crawl_datetime` (text) | 2 |
| SEIB | TV | `dx_seib.dx_seib_tv_retail_com` | 13,828 | `crawl_datetime` (text) | 2 |
| SEM | LDY | `dx_sem.dx_sem_ldy_retail_com` | 40,283 | `crawl_datetime` (text) | 2 |
| SEM | LDY_DRYER | `dx_sem.dx_sem_ldy_dryer_retail_com` | 3,899 | `crawl_datetime` (text) | 2 |
| SEM | REF | `dx_sem.dx_sem_ref_retail_com` | 46,104 | `crawl_datetime` (text) | 2 |
| SEM | TV | `dx_sem.dx_sem_tv_retail_com` | 31,920 | `crawl_datetime` (text) | 2 |
| SEUK | LDY | `dx_seuk.dx_seuk_ldy_retail_com` | 20,522 | `crawl_datetime` (text) | 2 |
| SEUK | LDY_DRYER | `dx_seuk.dx_seuk_ldy_dryer_retail_com` | 12,576 | `crawl_datetime` (text) | 2 |
| SEUK | REF | `dx_seuk.dx_seuk_ref_retail_com` | 21,997 | `crawl_datetime` (text) | 2 |
| SEUK | TV | `dx_seuk.dx_seuk_tv_retail_com` | 19,201 | `crawl_datetime` (text) | 2 |
| SIEL | LDY | `dx_siel.dx_siel_ldy_retail_com` | 132,197 | `crawl_datetime` (timestamp with time zone) | 3 |
| SIEL | REF | `dx_siel.dx_siel_ref_retail_com` | 157,940 | `crawl_datetime` (timestamp with time zone) | 3 |
| SIEL | TV | `dx_siel.dx_siel_tv_retail_com` | 158,503 | `crawl_datetime` (timestamp with time zone) | 3 |
| TSE | LDY | `dx_tse.dx_tse_ldy_retail_com` | 36,538 | `crawl_datetime` (text) | 2 |
| TSE | REF | `dx_tse.dx_tse_ref_retail_com` | 40,251 | `crawl_datetime` (text) | 2 |
| TSE | TV | `dx_tse.dx_tse_tv_retail_com` | 43,268 | `crawl_datetime` (text) | 2 |

모든 테이블의 id가 단독 기본 키이고 소유 시퀀스가 연결돼 있다. 시퀀스 할당 순서는 커밋 순서를 보장하지 않는다. DB 통계 초기화 이후 UPDATE 흔적은 29개 테이블, DELETE 흔적은 28개에서 확인했다. 이 통계에는 관리자 등 다른 쓰기 주체도 포함된다. id만 따라 새 행을 복사하는 방식은 기존 행의 변경을 놓칠 수 있다. 접속 역할은 모든 원천 테이블에서 소유자 역할을 사용할 수 있었다. 실제 인덱스 생성은 수행하지 않았다.

## 서버 설정

- 실행 중인 Gunicorn 마스터의 자식 워커는 3개였다. systemd ExecStart는 `--workers 3`을 지정한다. 별도의 timeout 옵션이나 프로젝트 Gunicorn 설정 파일은 없었으며 설치본 기본 timeout은 30초였다.
- nginx 1.24.0의 활성 설정에서 메인 location은 Gunicorn Unix 소켓을 사용했다. `proxy_read_timeout` 재정의가 없어 기본값 60초가 적용된다. 이는 연속 두 읽기 사이의 대기 한도다. [nginx 문서](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout)
- DEBUG는 false이고 운영 파일 캐시는 `/home/ubuntu/samsung_dsdx_monitoring/.cache/dx-monitoring/production`를 사용한다. `MONITORING_CACHE_DIR` 직접 지정은 없었다.
- Gunicorn 실행 환경과 동일한 환경으로 배포본의 Django 설정과 .env를 읽어 이력 재사용 범위 74개를 확인했다. 프로세스 시작 환경만 읽으면 .env에서 들어온 값을 놓친다.

| 법인 | DX_COLUMN_HISTORY_REUSE_SCOPES 적용 범위 |
|---|---|
| SEA | `LDY:Bestbuy`, `LDY:Costco`, `LDY:HomeDepot`, `LDY:Lowes`, `LDY_DRYER:Bestbuy`, `LDY_DRYER:Costco`, `LDY_DRYER:HomeDepot`, `LDY_DRYER:Lowes`, `REF:Bestbuy`, `REF:Costco`, `REF:HomeDepot`, `REF:Lowes`, `TV:Amazon`, `TV:Bestbuy`, `TV:Costco`, `TV:Walmart` |
| SEDA | `LDY:Casas Bahia`, `LDY:Magalu`, `REF:Casas Bahia`, `REF:Magalu`, `TV:Casas Bahia`, `TV:Magalu` |
| SEG | `LDY:Expert`, `LDY:MediaMarkt`, `LDY:OTTO`, `LDY_DRYER:Expert`, `LDY_DRYER:Mediamarkt`, `LDY_DRYER:OTTO`, `REF:Amazon`, `REF:Expert`, `REF:MediaMarkt`, `REF:OTTO`, `TV:Amazon`, `TV:Expert`, `TV:MediaMarkt`, `TV:OTTO` |
| SEIB | `LDY:ECI`, `LDY:MediaMarkt`, `LDY_DRYER:ECI`, `LDY_DRYER:MediaMarkt`, `REF:ECI`, `REF:MediaMarkt`, `TV:MediaMarkt` |
| SEM | `LDY:HomeDepot`, `LDY:Liverpool`, `LDY_DRYER:Coppel`, `LDY_DRYER:HomeDepot`, `LDY_DRYER:Liverpool`, `REF:HomeDepot`, `REF:Liverpool`, `TV:Liverpool`, `TV:Sam's Club`, `TV:Walmart` |
| SEUK | `LDY:AO`, `LDY:Currys`, `LDY_DRYER:AO`, `LDY_DRYER:Currys`, `REF:AO`, `REF:Currys`, `TV:Amazon`, `TV:Argos`, `TV:Currys` |
| SIEL | `LDY:Amazon`, `LDY:Flipkart`, `LDY:Jiomart`, `REF:Amazon`, `REF:Flipkart`, `REF:Jiomart`, `TV:Amazon`, `TV:Flipkart`, `TV:Jiomart` |
| TSE | `LDY:Homepro`, `REF:Homepro`, `TV:Homepro` |

## 저장 규칙

두 테이블에서 행 수와 고유 ID 수를 대조한 뒤 id와 query를 [원문 JSON](db-rule-queries-20261202.json)에 보관했다. 시계열 규칙은 3행 모두 query가 있고, 검증 규칙은 540행 중 182행에 query가 있다. 빈 값도 그대로 보관했다. 저장된 SQL 자체는 실행하지 않았다.

## 실행계획

배포 코드에서 읽기 SQL을 생성하고 동일한 바인드 값을 반영해 공용 조회 도구의 Explain 명령으로 97개 계획을 얻었다. L1은 국가별 수집일 기준 29일 컬럼 집계, L2는 SEA 중복 검증, L3는 판매처별 필드 누락과 SEA 크로스필드 및 활성 규칙 조회 표본이다. L1 컬럼 설정은 당시 운영 설정 1,372행을 사용했다. SIEL REF Amazon의 첫 시도는 10초 제한에서 취소되어 성공한 재시도와 함께 기록했다. 아래 순위는 선택한 SQL의 실행 시간 기준이다. 운영 전체 쿼리의 순위나 화면 표시 시간으로 해석할 수 없다. 서버에 pg_stat_statements 확장이 등록되지 않았다.

[실행계획과 상위 20개 SQL](db-explain-20261202.json)에는 Planning Time, Execution Time, BUFFERS와 각 실행 노드를 포함한다.

| 순서 | 범위 | DB 실행 ms | 공유 버퍼 hit | 공유 버퍼 read |
|---:|---|---:|---:|---:|
| 1 | L1:SIEL:LDY:Amazon | 3927.866 | 7,936 | 5,653 |
| 2 | L1:SIEL:TV:Amazon | 3752.700 | 24,815 | 6,301 |
| 3 | L1:SIEL:REF:Flipkart | 3127.674 | 20,803 | 3,573 |
| 4 | L1:SIEL:TV:Flipkart | 2144.785 | 39,404 | 6,633 |
| 5 | L1:SEG:LDY:MediaMarkt | 2004.961 | 26,362 | 2,478 |
| 6 | L1:SEG:TV:Amazon | 1998.157 | 59,014 | 3,817 |
| 7 | L1:SEG:REF:OTTO | 1633.208 | 39,197 | 2,708 |
| 8 | L1:SEG:REF:MediaMarkt | 1584.803 | 32,569 | 1,543 |
| 9 | L3:crossfield:sea_tv | 1569.671 | 89,562 | 92,480 |
| 10 | L1:SIEL:REF:Amazon | 1520.607 | 11,163 | 7,284 |
| 11 | L1:SEA:TV:Bestbuy | 1418.136 | 101,062 | 23,523 |
| 12 | L1:SEG:LDY:OTTO | 1237.076 | 27,543 | 2,244 |
| 13 | L1:SEG:REF:Amazon | 1207.873 | 44,288 | 2,190 |
| 14 | L1:SEA:TV:Amazon | 1112.883 | 96,430 | 16,012 |
| 15 | L1:SEA:TV:Walmart | 1012.700 | 104,767 | 20,769 |
| 16 | L1:SEA:REF:Lowes | 944.582 | 52,268 | 3,902 |
| 17 | L1:SEA:LDY:HomeDepot | 917.351 | 15,126 | 0 |
| 18 | L1:SEA:REF:Bestbuy | 815.425 | 23,477 | 27,035 |
| 19 | L1:SEUK:REF:Currys | 801.429 | 980 | 0 |
| 20 | L2:duplicate:SEA:ref:HomeDepot | 798.078 | 44,732 | 0 |

상위 후보의 필터 조건, 실제 행 수, 제거된 행 수와 반복 횟수는 JSON의 Plan에서 확인할 수 있다. 인덱스 우선순위는 화면 요청에서 해당 SQL의 호출 빈도·누적 시간과 함께 결정한다.
