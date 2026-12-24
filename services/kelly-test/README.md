# kelly-test: 연습용 Kelly

진짜 캘린더를 건드리지 않고 Kelly의 일정 관리를 시험합니다. 테스트 목록과 맞는 결과는 `cases.py`에 있습니다.

**빠진 파일:** 테스트 목록(`cases.py`, `test_cases.py`), 연습 달력(`base.py`), 재생(`replay.py`)은 개인 일정으로 만든 것이라 포함하지 않았습니다. 여기 있는 것은 실행 틀이고, `build`와 `run`에는 그 파일들이 필요합니다.

## 진짜와 가짜

| 그대로 씀 | 가짜 (`lab/`) |
|---|---|
| planner, hermes-broker, knowledge, Hermes 이미지 (`personal_ai-*:local`) | 구글 캘린더, 메일·학교, Discord 알림: `fake.mjs` |
| Hermes 플러그인·스킬(저장소의 지금 코드), `SOUL.md`, `config.yaml` | 시계: `clock.c` (모든 컨테이너가 같은 시각) |
| 모델 `gpt-5.4-mini` (llm-gateway 별칭 `kelly`) | 제목 짓기 같은 보조 모델(`kelly-aux`): `llm.mjs`가 "ok"로 답함 |

- `kelly.py`는 Discord 게이트웨이가 하는 일(플랫폼, 도구 목록, 메시지 앞의 시각)을 똑같이 합니다. Discord 화면 자체는 시험하지 않습니다.
- 지식 저장소는 2026-11-26 전까지의 대화만 있는 복사본입니다. 그 뒤 대화에는 테스트 문장과 답이 들어 있습니다.
- 데이터는 메모리에만 있고, 테스트마다 처음으로 돌아갑니다. 결과만 `data/kelly-test/runs/`에 남습니다(git 제외).

## 분리

별도 Compose 프로젝트 `kelly_test`입니다(2026-12-22). 호스트 포트, Discord 토큰, 구글 토큰, 진짜 볼륨이 없고 네트워크는 `internal`입니다. 진짜 스택과의 연결은 하나뿐입니다. `llm` 컨테이너가 진짜 llm-gateway에 모델 호출만 전달합니다. `run.py check`로 확인합니다.

## 쓰는 법

```powershell
python services/kelly-test/run.py build
python services/kelly-test/run.py up
python services/kelly-test/run.py check
python services/kelly-test/run.py run core --name core-1
python services/kelly-test/run.py run 5,W1 --times 3 --name try
python services/kelly-test/run.py report core-1
python services/kelly-test/run.py down
```

- `build`는 진짜 planner DB와 지식 백업(`scripts\stack.ps1 backup knowledge`)을 읽어 복사본을 만듭니다. 구글 토큰은 복사하지 않습니다.
- 플러그인이나 스킬을 고친 뒤에는 `run`만 다시 하면 됩니다. planner를 고쳤으면 이미지를 먼저 다시 빌드합니다.
- 하루 토큰 한도는 120만입니다(`KT_TOKENS_PER_DAY`). 다 쓰면 멈추고, 다음 날 같은 명령이 이어서 합니다.
- 새 일정 구조(V2)가 기본으로 켜져 있습니다. 옛 구조로 돌리려면 `KT_V2=0`을 준 뒤 `up`을 다시 합니다. 진짜 Kelly의 스위치는 따로입니다.
- 다른 모델이 답한 결과는 "무효"로 표시하고 세지 않습니다.
- 채점 규칙을 고치면 `report`가 저장된 기록으로 다시 채점합니다.

## Codex로 돌리기

무료 한도 대신 주인의 Codex 로그인으로 같은 테스트를 돌립니다. 로그인은 `kelly_test`의 `codex` 컨테이너에만 있고, 연습 Kelly와 진짜 스택은 그 컨테이너에 닿지 못합니다(`run.py check`).

```powershell
python services/kelly-test/run.py login
python services/kelly-test/run.py models
python services/kelly-test/run.py run core --codex gpt-6-luna --name codex-1
python services/kelly-test/run.py logout
```

- Codex에는 우리가 정한 하루 상한이 없습니다(2026-12-24). Codex 자체 한도에 닿으면(HTTP 429) 멈추고, 같은 명령이 이어서 합니다. 상한이 필요하면 `KT_CODEX_TOKENS_PER_DAY`를 줍니다.
- 추론 강도는 그 모델의 가장 낮은 값입니다. 진짜 Kelly와 다른 모델이면 마지막 확인은 `gpt-5.4-mini`로 다시 합니다.

## AI 없이 재생하기

```powershell
python services/kelly-test/replay.py
python services/kelly-test/replay.py 5,15b,x8
```

`replay.py`는 모델이 고를 만한 명령(실제로 틀렸던 것 포함)을 정해 두고, 코드가 진짜 planner에서 어떻게 처리하는지 봅니다. 토큰을 쓰지 않고 하나에 약 6초 걸립니다. `x…`는 주인 테스트 목록에 없는 추가 상황(되돌리기, 늦은 "응", 지어낸 시각 등)입니다. 모델이 말을 제대로 알아듣는지는 `run.py`로만 알 수 있습니다. 결과는 `data/kelly-test/runs/replay/`에 남습니다. `run.py`와 동시에 돌리지 않습니다.

## 일주일 연속 테스트 (G1~G12, H1~H45)

빈 캘린더(`calendar-empty.json`)에서 일주일치를 넣고, 같은 대화에서 빼기·옮기기·겹쳐 넣기·되돌리기를 이어서 합니다. 메시지마다 캘린더 전체를 있어야 할 모습과 대조합니다(`cases.py`의 `follow`). `python replay.py G1,G2,G3,G4,G5`(AI 없음, 약 1분) 또는 `python run.py run G1 --codex gpt-6-luna`(한 테스트에 약 40만 토큰 이상).

- `G…`는 한국어, `H…`와 `1e`~`25e`는 영어입니다. 2026-12-24부터 새 테스트는 영어로만 만듭니다.
- H는 4개 안팎씩 묶음으로 만들고, **한 번도 돌리지 않은 상태에서 먼저 씁니다.** 처음 돌린 결과만 "새 표현에서의 실력"으로 셉니다. 고친 뒤 다시 통과한 것은 고친 것이 맞는지만 보여 줍니다.
- 실제 실행을 AI 없이 다시 재생: `python replay.py en-h/H27-1`(실행 이름/테스트-번호). 모델이 그때 보낸 명령을 지금 코드에 넣습니다. 메시지마다 **첫 번째 호출만** 재생하므로, 두 번 부른 단계는 Codex로 확인해야 합니다.
- `run.py`와 `replay.py`를 동시에 돌리지 않습니다(같은 연습 planner를 씁니다).
