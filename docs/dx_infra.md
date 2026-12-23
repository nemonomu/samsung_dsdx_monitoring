# DX 인프라를 공용 홈페이지에 연결하기

공용 주소는 `/dx/infra/`입니다. 기존 홈페이지에 로그인하고 DX 이용 권한이 있으면 인프라 메뉴를 열 수 있습니다. 별도 관리자 조건은 없습니다. 공용 홈페이지에서 서버 작업에 쓰는 권한은 홈페이지 실행 환경에 설정합니다. 개인 PC의 AWS·GCP 로그인 정보는 가져오지 않습니다.

## 배포할 때 준비할 내용

- HTTPS로 접속할 수 있게 하고 홈페이지의 Python 환경에 `requirements.txt`의 패키지를 설치합니다.
- AWS는 홈페이지 서버에 [전용 IAM 역할](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_switch-role-ec2.html)을 연결합니다. 계정 번호를 따로 지정하지 않으면 EC2, 컨테이너 또는 웹 자격 증명으로 받은 실행 역할의 계정을 사용합니다. `DX_INFRA_AWS_ACCOUNT_ID`를 지정했다면 실제 계정이 일치해야 합니다.
- GCP는 서버 전용 [Google 기본 인증(ADC)](https://docs.cloud.google.com/docs/authentication/application-default-credentials)을 사용합니다. AWS 서버에서는 [워크로드 아이덴티티 제휴](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds)로 연결할 수 있습니다. 대상 프로젝트는 `DX_INFRA_GCP_PROJECT`를 우선 사용하고, 지정하지 않으면 ADC가 알려 준 프로젝트를 사용합니다. 제휴용 프로젝트와 VM 프로젝트가 다르면 대상 프로젝트를 지정하세요.
- 개인 PC에 설치할 프로그램은 없습니다. 계정 번호, 인증 파일, 키, 암호는 저장소에 추가하지 않습니다. 홈페이지의 DX 로그인과 클라우드 서버 권한은 별개입니다.

|기능|AWS|Google Cloud|
|---|---|---|
|상태와 접속 주소 조회|`ec2:DescribeInstances`|[`compute.instances.get`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/get)|
|원격 인증서 대조|등록한 인스턴스 ARN에만 [`ec2:GetConsoleOutput`](https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_GetConsoleOutput.html) 허용|기존 최초 접속 기록 유지|
|시작|`ec2:StartInstances`|[`compute.instances.start`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/start)|
|중지|`ec2:StopInstances`|[`compute.instances.stop`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/stop)|

시작·중지 권한은 DX 대상에만 부여합니다. 이 권한을 부여하면 DX 이용자 누구나 해당 서버를 제어할 수 있습니다. 처음에는 조회 권한으로 목록과 대상을 확인하는 것을 권장합니다. [AWS EC2 권한 설정 예시](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ExamplePolicies_EC2.html)를 참고하세요.

## 사용 방법

1. **AWS 연결** 또는 **GCP 연결**을 한 번 누르면 홈페이지 서버의 권한으로 등록된 서버 상태를 불러옵니다. 다른 화면에서 돌아오면 내 DX 로그인 세션의 마지막 결과와 조회 시각이 표시됩니다. **연결됨** 메뉴에서 **새로고침** 또는 **연결 해제**를 선택할 수 있습니다. 연결 해제는 내 화면에만 적용됩니다.
2. **시작**은 누르는 즉시 요청하며 **중지**는 대상 확인 후 요청합니다. 같은 서버를 쓰는 제품은 함께 바뀝니다. 전환 중에는 해당 서버만 다시 확인합니다.
3. 실행 중인 서버에서 **접속**을 누릅니다. 등록된 암호가 없으면 Windows 암호를 입력합니다. 인증에 성공하면 원격 화면을 열고, 이후 다른 PC에서 접속하는 DX 사용자도 같은 암호를 다시 입력할 필요가 없습니다. 암호가 바뀌면 **접속 암호 설정**에서 새 값을 등록합니다. 브라우저가 새 탭을 차단하면 DX 주소의 팝업을 허용하세요.
4. 편집 내용은 각 브라우저에만 남습니다. 클라우드 일정은 변경되지 않습니다. 재수집과 로그는 경로를 정한 뒤 연결할 예정입니다.

서버별 제품과 시간은 `local_dx_readonly/catalog.json`, 실제 연결을 허용하는 이름과 위치는 같은 폴더의 `monitor_regions.json`, `gcp_zones.json`에서 관리합니다. 화면에 이름만 추가해도 제어 권한이 생기지는 않습니다. [가짜 서버 미리보기](dx_infra_simulation.txt)는 공용 홈페이지 경로에서 분리했습니다.

## 브라우저 원격 데스크톱

- HTTPS에서만 사용합니다. DX가 로그인 권한과 서버의 현재 상태 및 연결 대상을 확인한 뒤 60초 동안 유효한 [Guacamole JSON 인증](https://guacamole.apache.org/doc/gug/json-auth.html) 링크를 발급합니다. 이 시간은 새 접속을 시작할 수 있는 시간입니다. 사용을 마치면 원격 탭도 닫으세요.
- 홈페이지의 `/etc/dx-infra-web/guacamole-json.key`와 중계 서비스의 `JSON_SECRET_KEY`는 동일한 128비트 난수를 32자리 16진수로 사용합니다. GCP는 기존 서버 전용 `gcp-rdp-user` 파일의 Windows 로그인 이름을 사용합니다. 공유 Windows 암호는 웹 서비스 계정만 접근하는 `~/.dx-infra-credentials/`에 암호화해 저장하며, 해당 인스턴스에만 연결됩니다. 게이트웨이 키가 바뀌거나 인스턴스가 교체되면 암호를 다시 등록해야 합니다. 암호가 틀리면 접속 암호 설정에서 다시 저장하세요.
- Guacamole과 guacd는 외부에 공개하지 않습니다. HTTPS의 `/guacamole/` 경로에서 Nginx가 `/dx/infra/gateway-access/`로 DX 권한을 확인한 뒤 WebSocket과 HTTP 터널을 중계합니다. 중계 요청은 로그에 기록하지 않습니다. 원격 서버에서 홈페이지 서버로부터 RDP 연결을 받을 수 있어야 합니다.
- 접속 암호가 등록되지 않은 서버는 **접속**을 누르면 DX 화면에서 암호를 받습니다. 홈페이지 서버의 `freerdp3-x11`이 Windows 인증만 확인하고, 인증에 성공하면 암호를 저장한 뒤 원격 화면을 엽니다. **접속 암호 설정**에서도 인증을 통과한 입력만 저장합니다. 실패한 값은 저장하지 않습니다.
- AWS는 접속하거나 암호를 등록할 때마다 해당 인스턴스의 최근 시작 이후 [EC2 시스템 로그에 기록된 인증서 지문](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/EC2_GetStarted.html)과 Windows가 제시한 인증서를 대조합니다. 일치하고 유효기간 안에 있으면 이번 접속에 새 SHA-256 지문을 자동 적용합니다. 공용 인증서 파일을 덮어쓰지 않습니다.
- AWS에서 **접속**을 누르면 현재 부팅의 인증서 기록이나 Windows 원격 응답을 기다리는 동안 같은 탭에서 5초 간격으로 최대 90초간 재확인합니다. 탭을 닫으면 추가 요청을 중단합니다. 지문 불일치, 잘못된 기록, 조회 권한 오류에는 재시도하지 않습니다. 관리자는 Windows 인증서와 최신 부팅 로그를 확인하세요. 인스턴스를 교체하면 홈페이지 역할의 로그 조회 대상 ARN도 갱신해야 합니다.
- GCP는 첫 접속의 RDP 인증서를 기억합니다. 변경되면 관리자가 서버를 확인하고 해당 기록을 갱신하세요.

### HTTPS 로그인과 응답 헤더

- 운영 Nginx의 `/etc/nginx/conf.d/dx-remote-https.conf`에서 HTTPS `server` 공통 설정에 `add_header Referrer-Policy no-referrer always;`를 두지 않습니다. 일반 로그인과 관리자 로그인은 Django의 `Referrer-Policy: same-origin`을 그대로 사용합니다. 공통 설정에 `no-referrer`가 있으면 로그인 폼을 제출할 때 브라우저가 `Origin: null`을 보내 Django가 CSRF 오류(403)로 요청을 거부할 수 있습니다.
- `/etc/nginx/dx-browser-rdp/guac.inc`의 `/guacamole/`에는 자체 `Referrer-Policy: no-referrer`를 유지합니다.
- 설정 변경 후 `nginx -t`가 통과하면 Nginx 설정을 다시 불러옵니다. HTTPS 로그인 페이지를 새로 열어 `Referrer-Policy: same-origin`만 내려오는지, 제출한 요청이 아이디와 비밀번호 확인 단계까지 도달하는지 확인합니다.
