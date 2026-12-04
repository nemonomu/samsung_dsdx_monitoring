# L3 크로스필드 0검사·CRITICAL 표시 조사

2026-12-02 0단계 화면 기록에서 9/21, 10/03, 10/17, 10/19, 10/25, 10/30, 11/26의 크로스필드 헤더에 `0 검사 · 0 이상치 · CRITICAL`이 표시됐다. 10/24는 최초에 같은 표시였으나 후속 관찰에서는 14,992 검사·0 이상·286 확인 필요로 달랐다. 10/30은 후속 관찰에서도 같은 0·CRITICAL 표시였다. 11/26은 별도로 필드 누락 판매처 배지에 `-`가 남아 부분 조회 가능성이 있다. 관찰 당시 수집값과 캐시는 고정하지 않았다. [최초 관찰](../tests/golden/l3_dashboard_baseline_20261202.json), [재관찰](../tests/golden/l3_dashboard_reobserved_20261202.json), [10/24·10/30 후속 관찰](../tests/golden/l3_dashboard_2026-12-02T02-04-28-331Z.json).

## 코드 경로와 격리 재현

- 대시보드는 크로스필드와 카테고리별 특성을 각각 요청한다. `fetchAPI`는 HTTP 오류나 JSON 해석 실패를 예외로 전달하고, 크로스필드 섹션 예외를 잡으면 `markLayer3SectionError`가 `checked: 0`, `failed: 0`, `status: ERROR`, `load_error: true` 항목을 만든다. 네트워크 오류도 예외 경로에 해당한다. `static/js/security.js:45`, `apps/dx/dx_layer3/static/dx_layer3/js/common.js:376`, `:488`.
- `renderData`는 검사 항목 중 `load_error` 또는 `status: ERROR`가 하나라도 있으면 그 카테고리 배지를 `CRITICAL`로 만든다. 따라서 오류 항목만 있으면 헤더가 `0검사·0이상·CRITICAL`이 된다. 오류 문구는 기본적으로 접힌 `category-content` 내부에 있다. `common.js:596`, `apps/dx/dx_layer3/static/dx_layer3/css/layer3.css:384`.
- 전체 합계는 `load_error` 항목을 제외하고 계산하므로 섹션 요청 실패가 있더라도 다른 섹션의 부분 합계와 `OK`가 표시될 수 있다. `common.js:333`. 이는 전체 검사가 정상 완료됐다는 뜻이 아니다.
- 운영에 배포됐다고 0-4에서 확인한 `3956eafbf3852925392cc1e5b48bba5cdca524f7`와 로컬의 위 JS·CSS는 Git diff가 없었다. 각 요청 시점의 실제 배포 버전은 별도로 관찰하지 않았다.

Node.js `vm`에서 현재 실제 `common.js`를 읽고, DOM만 가짜 객체로 제공해 `markLayer3SectionError`와 `renderData`를 실행했다. DB·웹 요청이나 형식검증은 실행하지 않았다. 결과는 두 번 반복해 같았다.

| 입력 | 헤더 결과 | 확인한 차이 |
|---|---|---|
| 크로스필드 섹션 요청 오류를 주입 | 0검사·0이상·CRITICAL | 접힌 영역에 `데이터 로딩 실패` 항목 생성. 다른 카테고리 10건은 전체 합계 10건·OK로 남음 |
| 개별 검사 `status: ERROR`, 검사·이상 각 0 | 0검사·0이상·CRITICAL | `hasLoadError`가 오류 상태를 우선함 |
| 정상 검사 `status: OK`, 검사·이상 각 0 | 0검사·0이상·OK | 정상 0과 구별됨 |
| 개별 검사 `status: CRITICAL`, 검사·이상 각 0 | 0검사·0이상·OK | 항목의 CRITICAL 글자만으로 헤더 CRITICAL이 되지는 않음 |

## 당시 원인과 한계

저장된 7개 화면 자료에는 접힌 검사 상세, 해당 섹션 HTTP 상태·본문·브라우저 콘솔·서버 오류 로그가 없다. 캡처의 `section_error_displayed: false`는 접힌 상세 문구를 읽지 못한 결과이므로 성공 증거가 아니다. 따라서 **섹션 요청 실패와 개별 검사 ERROR 중 어느 경로였는지, 실패가 있었다면 HTTP 오류·응답 파싱·서버·DB·네트워크 중 무엇이 원인인지 확정할 수 없다.** 0검사·CRITICAL만으로 정상 0건이라고 판정할 수 없고, 이후 표시가 바뀐 10/24도 최초 실패 원인을 증명하지 않는다.

이번 재현은 실제 UI 코드의 입력을 격리 환경에서 주입한 시험이며 당시 운영 요청의 재생이 아니다. L3 기능·설정·운영 환경은 변경하지 않았다. 다음에 실제 원인을 확인하려면 해당 시점 섹션 응답 상태·본문과 서버 오류 기록을 같은 요청에 연결해야 한다.
