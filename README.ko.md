<p align="center">
  <a href="docs/kelly-logo.svg"><img src="docs/kelly-banner.svg" width="100%" alt="Kelly — 나만의 AI 운영체제"></a>
</p>

<p align="center">
  <strong>Kelly는 하루 일정 관리부터 학습 기록, 코드 검토까지 돕는 개인용 AI 비서입니다. 내 컴퓨터에서 직접 운영합니다.</strong>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="#kelly와-보내는-하루">사용 예시</a> ·
  <a href="#플래너-실행해-보기">빠른 시작</a> ·
  <a href="#서비스-구조">서비스 구조</a>
</p>

## Kelly와 보내는 하루

실습이 30분 늦게 끝났습니다. 오후 수업은 그대로인데 공부할 시간이 줄었어요. 이럴 때 Discord에서 개인 비서 **Kelly**에게 이야기합니다.

> 실습이 30분 늦어져서 2시 반에 끝났어. 여섯 문제 중 네 개 풀었어. 4시 수업은 그대로 두고, 다음에 한 시간 비는 곳으로 공부 시간을 옮겨줘.

이 요청을 예로 들면 다음과 같은 흐름을 목표로 합니다.

| 단계 | 동작 |
| --- | --- |
| 실제 진행 상황 기록 | 예상 시간과 실제 종료 시각, 진행량, 메모를 함께 남깁니다. 잘못 말한 내용을 정정해도 이전 기록이 남습니다. |
| 빈 시간 찾기 | 플래너가 고정 일정과 마감을 확인합니다. 이 예시에서는 수업 전인 오후 2시 반부터 3시 반까지 한 시간이 비어 있습니다. |
| 캘린더에 반영 | 확정한 일정은 Google Calendar의 **Kelly** 전용 캘린더에 표시됩니다. 거기서 직접 시간을 옮기면 플래너도 반영합니다. |

기록이 쌓이면 어떤 일에 예상보다 시간이 더 걸리는지 비교할 수 있습니다. 캘린더에서 시간이 지났다는 이유만으로 작업을 완료 처리하지 않습니다.

> [!NOTE]
> 개인 환경에서 개발 중인 프로젝트입니다. 위 대화는 사용 예시이며, 대화로 일정을 옮기거나 여러 날의 계획을 짜는 기능은 계속 검증하고 있습니다.


## 플래너 실행해 보기

일정 계산은 언어 모델 없이 코드로 처리합니다. **Node.js 22.13 이상**과 npm이 있으면 저장소를 내려받은 뒤 루트에서 테스트할 수 있습니다. Discord 계정이나 Google 인증 정보, Docker가 필요하지 않습니다.

```powershell
cd services\planner
npm ci
npm run build
npm test
```

[일정 계산 코드](services/planner/src/schedule.ts)와 [테스트 사례](services/planner/src/planner.test.ts)를 보면 마감, 짧은 빈 시간, 이미 시작한 일정을 어떻게 처리하는지 알 수 있습니다.

## 서비스 구조

Kelly는 [Hermes](services/hermes-integration/README.md)에서 동작합니다. [브로커](services/hermes-broker/README.md)가 허용된 요청인지 검사하고 대상 서비스에 필요한 인증 정보를 붙입니다. [대시보드](services/dashboard/README.md)는 자체 서버가 Controller를 호출하므로 인증 토큰이 브라우저에 전달되지 않습니다.

| 영역 | 할 수 있는 일 | 관련 문서 |
| --- | --- | --- |
| 일정 | 할 일을 시간대별로 배치하고 Discord로 하루 계획과 알림을 받습니다. | [플래너](services/planner/README.md) · [알림](services/notifier/README.md) |
| 지식 | 메모, 첨부 문서, 학교 공지에서 나온 정보의 출처와 수정 이력을 확인합니다. | [지식 저장소](services/knowledge/README.md) · [학교 연동](services/school/README.md) |
| 학습 | 아이디어를 모으고 목표를 정한 뒤 학습 로드맵의 버전을 비교합니다. | [학습](services/learning/README.md) |
| 코딩 | Claude나 Codex에 작업을 맡기고 변경 내용을 검토합니다. 테스트를 통과하고 별도 게시 승인을 받아야 게시할 수 있습니다. | [제어 서비스](services/controller/README.md) · [워커](services/worker/README.md) · [테스트 실행기](services/test-runner/README.md) |
| 운영 | 서비스 간 연결과 모델 사용량을 확인합니다. | [서비스 지도](services/service-map/README.md) · [LLM 게이트웨이](services/llm-gateway/README.md) |


## 전체 시스템 운영

현재 운영 환경은 **Windows, Docker Desktop과 WSL2, PowerShell**입니다. 저장소에는 개인 설정, 계정 인증 정보, 운영 데이터가 포함되지 않습니다. [스택 관리 스크립트](scripts/stack.ps1)가 Compose 파일을 함께 불러오며, 실행 중인 스택을 변경하는 명령은 원본 폴더 `D:\personal_ai`에서만 허용합니다.

이미 설정이 끝난 컴퓨터에서는 저장소 루트에서 다음 명령으로 상태를 조회할 수 있습니다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 ps
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 unhealthy
```

기본 포트는 8710입니다. 같은 컴퓨터에서 [대시보드](http://127.0.0.1:8710)를 열어 보세요. 별도 작업 폴더에서 Compose를 다시 띄우면 빈 저장 공간이 생기거나 Discord 봇이 두 번 연결될 수 있습니다.

**데이터 처리 범위**<br>
서비스는 내 컴퓨터에서 실행되며 Discord, Google Calendar, 설정된 AI 제공자에게는 각 기능에 필요한 데이터가 전송됩니다. `secrets/`, `data/`, `workspaces/`는 공개하지 마세요.

이 저장소에는 아직 오픈 소스 라이선스가 명시되어 있지 않습니다.
