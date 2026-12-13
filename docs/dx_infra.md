# DX 인프라를 공용 홈페이지에 연결하기

공용 주소는 `/dx/infra/`입니다. 기존 홈페이지에 로그인하고 DX 이용 권한이 있으면 인프라 메뉴를 열 수 있습니다. 별도 관리자 조건은 없습니다. 공용 홈페이지에서 서버 작업에 쓰는 권한은 홈페이지 실행 환경에 설정합니다. 개인 PC의 AWS·GCP 로그인 정보는 가져오지 않습니다.

## 배포할 때 준비할 내용

- HTTPS로 접속할 수 있게 하고 홈페이지의 Python 환경에 `requirements.txt`의 패키지를 설치합니다.
- AWS는 실행 환경에 `DX_INFRA_AWS_ACCOUNT_ID`로 대상 계정 번호를 지정하고, [Boto3 인증 방식](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html)에 맞춰 홈페이지 전용 역할을 연결합니다. 프로그램은 로그인한 계정이 맞는지 확인한 후 등록된 리전에서 서버 이름을 조회합니다.
- GCP는 실행 환경에 `DX_INFRA_GCP_PROJECT`로 프로젝트 ID를 지정하고 [Google 기본 인증(ADC)](https://docs.cloud.google.com/docs/authentication/application-default-credentials)을 설정합니다. 홈페이지가 AWS에서 실행된다면 워크로드 아이덴티티 제휴를 사용할 수 있습니다.
- 계정 번호, 인증 파일, 키, 암호는 저장소에 추가하지 않습니다. 한쪽 설정이 비어 있으면 그쪽은 연결되지 않습니다.

|기능|AWS|Google Cloud|
|---|---|---|
|상태와 접속 주소 조회|`ec2:DescribeInstances`|[`compute.instances.get`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/get)|
|시작|`ec2:StartInstances`|[`compute.instances.start`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/start)|
|중지|`ec2:StopInstances`|[`compute.instances.stop`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/stop)|

시작·중지 권한은 DX 대상에만 부여합니다. 이 권한을 부여하면 DX 이용자 누구나 해당 서버를 제어할 수 있습니다. 처음에는 조회 권한으로 목록과 대상을 확인하는 것을 권장합니다. [AWS EC2 권한 설정 예시](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ExamplePolicies_EC2.html)를 참고하세요.

## 사용 방법

1. **AWS 연결** 또는 **GCP 연결**을 누릅니다. 첫 방문에는 클라우드로 요청을 보내지 않습니다. 다른 메뉴를 다녀오면 로그인 세션에 남은 마지막 결과와 확인 시각을 표시합니다. 연결됨 메뉴에서 **새로고침**과 **연결 해제**를 선택할 수 있습니다.
2. **시작**은 누르는 즉시 요청하며 **중지**는 대상 확인 후 요청합니다. 같은 서버를 쓰는 제품은 함께 바뀝니다. 전환 중에는 해당 서버만 다시 확인합니다.
3. **접속**을 누르면 실행 중인 서버의 RDP 파일을 받습니다. Windows에서 파일을 열고 서버의 Windows 계정으로 인증합니다. AWS 파일에는 기본 관리자 이름을 넣고 GCP 파일에서는 사용자를 직접 선택합니다. 파일에 암호를 넣지 않습니다. PC에서 서버에 접속할 수 있는 네트워크 경로가 필요합니다.
4. 편집 내용은 각 브라우저에만 남습니다. 클라우드 일정은 변경되지 않습니다. 재수집과 로그는 경로를 정한 뒤 연결할 예정입니다.

서버별 제품과 시간은 `local_dx_readonly/catalog.json`, 실제 연결을 허용하는 이름과 위치는 같은 폴더의 `monitor_regions.json`, `gcp_zones.json`에서 관리합니다. 화면에 이름만 추가해도 제어 권한이 생기지는 않습니다. [가짜 서버 미리보기](dx_infra_simulation.txt)는 공용 홈페이지 경로에서 분리했습니다.
