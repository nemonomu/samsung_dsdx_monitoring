# 2026-12-02 로컬 연결 풀 화면 비교

> **L3 확인 제한:** 이 비교의 L3 화면이 형식 관련 공유 함수를 호출했는지는 당시 확인하지 않았다. L3 수치와 결과는 관찰 기록으로 보존하되 금지 범위를 지킨 검증 통과 근거로 사용하지 않는다. [후속 정정](l3-cross-success-error-20261203.md)

## 범위와 조건

운영 URL, 운영 DB, SSH, 배포를 사용하지 않았다. 기존 Django의 L2·L3 템플릿, JavaScript, 뷰와 API를 Ego Lite에서 `127.0.0.1`로 열었다. 별도 모의 화면이나 API 응답 대체는 사용하지 않았다. 인증만 로컬 테스트 사용자로 대체했고 세션 이력은 회차별 임시 SQLite에 두었다. 외부 네트워크는 서버 연결 제한과 브라우저 CSP로 막았다.

UTF8 독립 PostgreSQL의 합성 fixture를 사용했다. 원천은 NULL인 SKU 1개와 정상 SKU 1개, L3 Amazon의 전일·당일 SKU 비교용 2행 및 최소 설정 테이블이다. 앱에서 PostgreSQL 연결은 읽기 전용이고 주소와 포트를 해당 임시 인스턴스로 제한했다. 데이터 해시는 모든 회차 전후 `687248b8fb69d3f6619adc54ea737c1b23e2a0f3b20395fe4ccc9d5f036a79db`였다.

`DX_DB_POOL_SIZE=0`과 `4`를 OFF·ON 교차 순서로 각각 세 번 실행했다. 각 회차에 새 Django 프로세스, 빈 앱 캐시, 별도 Ego 작업 공간 및 브라우저 캐시 비활성을 적용했고 PostgreSQL을 재시작해 공유 버퍼를 초기화했다. OS 파일 캐시는 통제하지 못했다. 여섯 회차 전후 앱 소스 해시 `97733ddd65ad6f7c0eaff0d4d16117b5da68374a71ab6456d56f408c2a791a21`이 같았다. 소수 합성 데이터·로컬 개발 서버의 관찰이므로 운영 속도나 배포 환경의 성능을 추정하지 않는다.

## 결과

각 회차는 L2 기본 화면 → L2 NULL fixture 집중 화면 → L3 기본 화면 순서다. 표시 시각은 해당 페이지 탐색 시작부터 선택한 화면 영역의 마지막 관찰된 값이 표시될 때까지이며, 오류 표시도 포함한다. 연결 시간은 화면 요청 중 실제 `psycopg2.connect` 호출과 UTF8 클라이언트 설정의 시간 합이다. 동시 연결 시간이 겹칠 수 있어 화면 경과 시간과 합산하거나 동일시하지 않는다. 사전 로컬 DB 식별 확인과 fixture 해시 확인 연결은 화면 요청이 아니어서 제외했다.

| 항목 | 풀 OFF 중앙값 (범위) | 풀 ON 중앙값 (범위) |
|---|---:|---:|
| 세 화면 합계 물리 연결 횟수 | 33회 (매회 33) | 4회 (매회 4) |
| 세 화면 물리 연결 시간 합 | 1,135.710ms (1,054.889~1,303.399ms) | 182.244ms (154.840~182.863ms) |
| L2 기본 화면 마지막 표시, 오류 포함 | 1,990ms (1,901~2,421ms) | 2,024ms (2,009~2,028ms) |
| L2 NULL fixture 집중 화면 표시 | 207ms (205~263ms) | 185ms (178~208ms) |
| L3 필드 누락 1건·1필드 표시 | 568ms (522~654ms) | 266ms (252~307ms) |
| L3 선택 영역 마지막 표시, 오류 포함 | 654ms (577~713ms) | 349ms (320~376ms) |

OFF의 화면별 물리 연결은 L2 기본 8회, L2 집중 7회, L3 기본 18회였다. ON은 첫 L2 화면에서 4개를 만든 뒤 L2 집중과 L3에서 새 연결 0개였다. 측정된 연결 시도는 모두 성공했다. `pool_ui_analyze.py`의 표시 시각은 영역별 최종 텍스트가 최초로 관찰된 시각의 최댓값이다. 전반적인 네트워크 종료나 HTML 구조 전체의 동일성을 뜻하지 않는다.

여섯 회차 모두 선택 영역의 표시 텍스트·숫자·상태가 일치했고 관찰한 고유 요청의 HTTP 상태와 허용된 응답 요약·오류도 일치했다. L2 집중 화면은 `2건 검사 | 1건 오류`, SKU NULL 1건이었다. L3 Amazon 필드 누락은 1건·1필드·WARNING이었다. L2 집중 화면의 ON 2회차에는 동일한 세션 상태 요청이 한 번 더 있었지만 고유 결과는 같았다. 모든 화면의 관찰은 대기 상태 없이 끝났다.

**전체 화면 성공으로 볼 수 없다.** 합성 DB에 SIEL 원천·일부 설정과 컬럼이 없어 L2 기본 화면은 세 영역 모두 ERROR였다. L3 크로스필드 응답도 `error`를 포함했는데 화면에는 1검사·0이상·OK로 표시됐다. 이 불일치는 양쪽 풀 설정에서 동일하게 관찰되었으며, 정상 L3 크로스필드 결과를 검증한 것이 아니다. 로컬 예비 결과는 풀 경합 수정 전 [별도 자료](pool-ui-preliminary-20261202.json)에 보존했고 최종 수치에 섞지 않았다.

[최종 원자료](pool-ui-comparison-20261202.json)와 [계산 결과](pool-ui-summary-20261202.json)에는 회차별 표시 변이, 응답 요약, 오류, 연결 기록과 시각이 있다. 요청 결과 동일성 비교는 같은 결과의 중복 요청을 합쳐 비교한다. 요청 횟수는 별도로 보존한다.

## 재현

필요 조건은 Django 의존성이 설치된 Python, Ego Lite, 로컬 PostgreSQL 바이너리다. 아래 fixture 생성은 고유한 임시 디렉터리와 루프백 포트를 만들고 합성 데이터만 넣는다. 두 번째 명령은 반환된 `root`를 사용해 6회 실행하고 자신이 시작한 Django 및 PostgreSQL만 종료한다. 이미 `comparison.json`이 있는 fixture는 덮어쓰지 않는다.

```powershell
$python = 'C:\Users\User\Desktop\모니터링 페이지\layer1-local-lab\.venv\Scripts\python.exe'
$pgBin = Join-Path $env:TEMP 'codex-dx-profile-pg-20261202\minimal\pgsql\bin'
& $python scripts\pool_ui_fixture.py --pg-bin $pgBin
# 위 출력의 root를 아래 변수에 넣는다.
$fixture = '<출력된 root>'
$ego = (Get-Command ego-browser).Source
& $python scripts\pool_ui_run.py --fixture $fixture --ego $ego
$env:PYTHONIOENCODING = 'utf-8'
& $python scripts\pool_ui_analyze.py (Join-Path $fixture 'comparison.json')
```

실행 원자료와 테스트 서버 로그는 fixture 디렉터리에 남는다. 서버 기동 전 실제 PostgreSQL 데이터 디렉터리가 fixture 경로인지 확인하고, 그 외 PostgreSQL 접속과 외부 TCP 접속은 거부한다. 출력을 저장할 때는 로컬 합성 화면값이 포함되는 점을 확인한다.
