# knowledge

주인(사용자)에 대한 모든 것을 쌓아 두는 지식 저장소입니다. 목표는 "말하지 않아도 AI가 알고 있는 것"입니다. LLM 없이 정해진 코드로만 동작하고, Hermes(Kelly)는 broker를 거쳐 정해진 도구(`personal_ai_knowledge`)와 메모리 제공자 플러그인(`personal-ai-knowledge`)으로만 씁니다.

## 4층 구조

| 층 | 무엇 | 누가 쓰나 | 바뀌나 |
|---|---|---|---|
| 0 원본 (`raw_items`) | 모든 대화 한 턴, 첨부 문서(원본 파일 + 뽑은 텍스트), 메모, 학교 소식(공지·Piazza 글·메일) | 자동 (Hermes 메모리 제공자, school 서비스), `note` | **절대 안 바뀜** (DB 트리거로 수정·삭제 차단) |
| 1 활동 기록 (`activities`) | 언제, 무엇을, 몇 분, 결과, 느낌, 관련 문서 | Kelly `activity_add` | 고치기·숨기기 가능, 기록 남음 |
| 2 위키 문서 (`pages`, `facts`, `links`) | 주제마다 한 장: 요약 + 날짜·출처가 있는 사실 + 다른 문서 링크 | Kelly `page_save`, `fact_add`, `fact_change`, `link` | 사실을 고치면 옛 사실은 `superseded`로 남음 |
| 3 프로필 | `me` 문서(나에 대한 요약과 사실) + 문서 목록 | Kelly | Hermes 시스템 프롬프트에 짧게 들어감 |

모든 변경은 `change_log`에 누가(hermes / operator / system / dashboard), 무엇을, 이전 값과 이후 값까지 남습니다. `page_save`, `link`에도 선택으로 `reason`을 줄 수 있고, 주면 기록에 남습니다.

### 고치기와 지우기

| 요청 | 방법 | 남는 것 |
|---|---|---|
| "틀렸어, 이렇게 바꿔줘" | `fact_change`, `activity_change`, `page_save` | 옛 값은 기록에 남음 |
| "지워줘" (기본) | `remove`/`archived`: 검색·회상에서 숨김 | 기록에 남음 |
| "완전히 지워줘" | `purge` (원본·사실·활동·문서): 행, 검색 조각·벡터, 사실의 옛 버전, 원본 파일, 변경 기록의 내용까지 삭제 | 이유만 적힌 묘비(tombstone) |

원본(0층)은 평소 DB 트리거로 수정·삭제가 막혀 있고, `purge` 코드만 같은 트랜잭션 안에서 허용 목록(`purge_allow`)에 넣어 지울 수 있습니다. Kelly는 주인의 명시적인 OK(`confirmed_by_user`) 없이는 purge를 보내지 못합니다.

문서 종류: course, topic, goal, project, person, habit, place, org, other (+ `me`).
활동 종류: study, class, assignment, exam, project, coding, reading, experiment, exercise, chore, errand, social, work, rest, health, other.

### 사실 종류 (`facts.kind`, 스키마 3)

사실마다 무엇을 기록했는지 종류를 하나 붙일 수 있습니다. 플러그인 코드는 단어(정규식) 대신 이 종류로 사실을 고릅니다(약점 → `mistake`, 점수 → `score`, 시험 시간 → `exam` …). 비어 있으면(`null`, 종류가 생기기 전 사실) 예전 단어 규칙을 그대로 씁니다.

| 종류 | 뜻 |
|---|---|
| `score` | 시험·퀴즈·과제 결과 (36/40 (90%)) |
| `mistake` | 잃은 점수, 실수, 약점 |
| `exam` | 시험 날짜·시간·장소 |
| `deadline` | 마감일 |
| `grading` | 배점, 비중, 감점 규칙 |
| `resource` | 교재, 노트, 연습문제 목록 |
| `habit` / `preference` / `other` | 습관, 선호·피드백, 그 밖 |

- `POST /facts`에 `kind`(선택). 틀린 값은 400.
- `POST /facts/:id`에 `kind`만 보내면 같은 사실의 종류만 바꿉니다(`retype`으로 기록). 글을 바꿀 때 `kind`를 안 주면 예전 종류를 이어받고, `kind: null`이면 비웁니다.
- 기존 사실에 종류 붙이기: `services/hermes-integration/scripts/backfill_fact_kinds.py` (LLM 없이 단어 규칙, 기본은 dry-run).

## 검색

- **키워드**: SQLite FTS5. 단어 앞부분 검색이라 "CSC303은", "헬스를"처럼 조사가 붙어도 찾습니다(질문 쪽 조사도 떼어 냅니다).
- **의미**: Ollama(이 PC)의 `bge-m3`로 만든 1024차원 벡터를 int8로 압축해 sqlite-vec(`vec_items`)에 저장하고, 가까운 300개를 C 코드로 찾습니다(수십만 조각까지). 새 항목은 몇 초 안에 백그라운드에서 벡터가 만들어집니다. Ollama가 꺼져 있으면 키워드 검색만 합니다.
- 두 결과를 순위 기준(RRF)으로 합칩니다. 원본은 1,200자 조각으로 나눠 검색하고, 한 원본은 결과에 한 번만 나옵니다.
- **자동 회상** (`/recall`): Kelly가 답하기 전에, 메시지와 분명히 관련된 문서·사실·활동만 최대 6줄(약 1,000자) 붙입니다. 키워드가 맞거나 의미 유사도가 0.5 이상일 때만이고, 관계없는 메시지에는 아무것도 붙지 않습니다.
- **한국어 질문 → 영어 문서** (2026-11-26): 저장 내용은 영어입니다(아래 "저장 언어"). 질문이 어떤 문서의 제목이나 별칭을 담고 있으면(공백·조사 무시, "선형대수는") 그 문서의 다른 이름(영어 제목, 다른 별칭)도 키워드 검색에 더합니다. 그래서 "선형대수 기말 언제야"가 별칭 `선형대수`를 통해 "Linear Algebra" 문서와 그 영어 사실을 찾고, 반대로 영어 질문도 옛 한국어 사실을 찾습니다. 의미 검색(bge-m3)은 원래 여러 언어를 함께 다룹니다. 짧은 영어 이름(2~3자)은 단어가 통째로 맞을 때만 씁니다.

## 저장 언어 (2026-11-26)

주인은 거의 모든 것을 영어로 배우므로 저장하는 내용(문서 제목·요약, 사실, 활동 제목)은 영어로 씁니다. 한국에만 해당하는 것(한국 주소, 한국 기관, 한국어로만 뜻이 있는 고유명사)만 한국어로 둡니다. 주인이 쓰는 한국어 이름은 문서 별칭에 넣습니다(title "Linear Algebra", aliases ["MAT301", "선형대수"]). Kelly와 대화하는 언어는 그대로입니다.

- 기본 문서: `me` = "Me (owner)", `preferences` = "Preferences and feedback". 예전 한국어 제목("나 (owner)", "취향과 피드백")으로 만들어진 저장소는 **서비스 시작 때 한 번** 영어 제목으로 바뀌고(같은 `savePage` 경로, change_log에 actor `system`과 이유), 옛 제목은 별칭으로 남습니다. slug는 바뀌지 않습니다. 주인이 직접 바꾼 제목·요약(옛 기본값과 다른 값)은 건드리지 않고, 두 번째 시작부터는 아무것도 하지 않습니다.
- 매일 밤 정리의 문구(일간·주간 정리, 활동·시간·최근 사실)는 영어입니다. 이미 저장된 옛 정리 원본은 원본이라 그대로입니다.
- 매일 밤 정리가 주인 메시지에서 뽑는 활동 제목은 영어로 저장합니다("오늘 CSC303 5장 1시간 반 복습했어" → "CSC303 chapter 5 review", 90분). 흔한 한국어 낱말만 코드로 바꾸고, 모르는 한국어가 남으면 "<과목 코드> <종류>"(예: "CSC301 study")로 씁니다. 주인 말 그대로는 연결된 원본에 있습니다. 영어 보고("I studied CSC301 for 1.5 hours yesterday", "worked out for half an hour")도 읽습니다.
- 이미 있는 한국어 항목은 자동으로 바꾸지 않습니다. 주인이 승인한 목록만 `scripts/english-apply.mjs`로 정해진 API(`POST /pages`, `POST /facts/:id`, `POST /activities/:id`)를 통해 바꿉니다. 기본은 미리보기(dry-run)이고 `--apply`를 줘야 바꿉니다. 제안 뒤 바뀐 항목은 건너뛰고, 사실은 옛 버전이 superseded로 남으며 날짜·종류가 유지됩니다. 결과는 제안 파일 옆 `apply-<시각>.json`에 남습니다.

## Hermes 연결 (`services/hermes-integration/plugins/personal-ai-knowledge`)

Hermes의 메모리 제공자(`memory.provider: personal-ai-knowledge`, `data/hermes/config.yaml`)로 연결됩니다. Hermes 내장 메모(MEMORY.md / USER.md)는 그대로 쓰이고, 이 저장소가 그 옆에 붙습니다.

- `sync_turn`: 대화 한 턴이 끝나면 원본으로 저장 (같은 턴은 한 번만). 메시지에 첨부 파일 경로가 있으면 원본 파일과 텍스트도 저장.
- `prefetch`: 답하기 전 자동 회상.
- `system_prompt_block`: 사용 규칙 + 프로필 + 문서 목록.
- 저장 전에 비밀번호, API 키, 토큰, Discord 웹훅 주소 같은 것은 `[redacted:…]`로 바꿉니다.
- 하위 에이전트, cron 실행은 저장하지 않습니다.

## API (8092, 호스트 포트 없음, `X-Knowledge-Key`)

| 경로 | 내용 |
|---|---|
| `GET /status` | 개수, 벡터 수, 의미 검색 모델 |
| `POST /raw`, `POST /raw/document`, `GET /raw`, `GET /raw/:id` | 원본 저장·목록·읽기 (긴 원본은 8천 자씩) |
| `GET /pages`, `POST /pages`, `GET /page?ref=` | 문서 목록·만들기/고치기·보기 |
| `POST /facts`, `POST /facts/:id` | 사실 추가, 고치기(옛 사실 보존)/빼기, 종류(`kind`) 붙이기 |
| `GET /facts?kind=&type=&page=&limit=&offset=` | 여러 문서의 사실 목록 (`kind=none`: 종류 없는 사실, 보관된 문서 제외, 최대 500개씩). broker에는 열려 있지 않음 |
| `POST /links` | 문서 연결/해제 |
| `POST /activities`, `POST /activities/:id`, `GET /timeline` | 활동 기록 |
| `GET /profile`, `GET /search`, `GET /recall`, `GET /graph`, `GET /changes` | 프로필, 검색, 자동 회상, 그래프(Kelly용 요약), 변경 기록 |
| `GET /graph/view?facts=&archived=&type=&maxPages=&maxFacts=` | 그래프 뷰용 그래프 (아래 "대시보드 그래프 페이지") |
| `GET /facts/:id` | 사실 하나 전체(글 전체, 상태, 출처 id, 새 버전 id) |
| `POST /edit/facts/:id`, `POST /edit/facts/:id/archive`, `POST /edit/pages`, `POST /edit/links` | **dashboard 전용**: 주인이 그래프 페이지에서 고치기 (아래) |
| `POST /purge` | 영구 삭제 (위 표) |
| `GET /raw/by-sha/:sha`, `POST /raw/file` | **운영자 전용**: 대량 가져오기 (중복 확인, 이미 blob 폴더에 복사된 파일 등록 + 크기·해시 재확인) |

`/graph`는 문서를 점으로, 링크와 "같은 활동에 함께 나온 문서"를 선으로 돌려줍니다.

## 대시보드 그래프 페이지 (client `dashboard`)

Obsidian 그래프처럼 문서·사실·링크를 보고, 필요하면 주인이 직접 고치는 페이지(Dashboard)를 위한 길입니다. Dashboard 쪽 페이지는 아직 없습니다.

**읽기** `GET /graph/view`

| 매개변수 | 뜻 (기본) |
|---|---|
| `facts=1` | 사실도 점으로 (기본 0: 문서만) |
| `archived=1` | 보관한 문서와 보관한 사실(`status: removed`)도 (기본 0) |
| `type=course` | 이 종류의 문서만 |
| `maxPages` / `maxFacts` | 최대 개수 (기본 500 / 2000, 최대 2000 / 5000). `me`가 맨 앞, 그다음 최근에 바뀐 문서 순 |

돌려주는 것: `pages[]`(id, slug, title, type, aliases, archived, counts{facts, archivedFacts, activities}, updatedAt), `facts[]`(id, page=slug, text=200자 발췌, clipped, kind, status, observedOn, updatedAt; `facts=1`일 때만), `links[]`(source, target, relation, note: 둘 다 포함된 문서일 때만), `doneTogether[]`(source, target, weight: 같은 활동에 함께 나온 문서, 최대 2000), `totals`, `truncated`(잘렸는지), `vocab`(문서 종류, 사실 종류 목록). 옛 버전 사실(`superseded`)은 점이 아니고 기록에만 있습니다. 모르는 매개변수는 400.

**고치기** (모두 `reason` 필수, 300자 이하; `change_log`에 actor `dashboard`와 이유가 남음; 완전 삭제 없음)

| 경로 | 본문 | 하는 일 |
|---|---|---|
| `POST /edit/facts/:id` | `text?`, `kind?`(null = 비움), `reason` | 글을 바꾸면 새 사실(새 id)이 생기고 옛 사실은 `superseded`로 남음(관찰 날짜는 유지). `kind`만이면 같은 사실에서 종류만(`retype`) |
| `POST /edit/facts/:id/archive` | `archived: true/false`, `reason` | 보관(`removed`, 검색·답에서 빠짐) / 되살리기(`restore`) |
| `POST /edit/pages` | `page`(slug), `title?`, `aliases?`, `archived?`, `reason` | 제목·다른 이름 바꾸기, 보관/되살리기. `me`, `preferences`는 보관 불가 |
| `POST /edit/links` | `from`, `to`(slug), `relation`, `note?`, `remove?`, `reason` | 링크 추가/삭제 (`done_together`는 계산값이라 불가) |

- 문서는 slug로만 찾습니다(오타로 새 문서가 생기거나 다른 문서가 바뀌지 않게). 없으면 404.
- 제목이나 다른 이름이 이미 다른 문서를 가리키면 409(이름으로 찾을 때 헷갈리지 않게). 같은 문서에 같은 글의 사실이 이미 있으면 409. 옛 버전·보관된 사실을 고치려 하면 409.
- 바뀐 게 없으면 `changed: false`, 기록도 안 남깁니다. 결과에는 바뀐 사실/문서가 들어 있습니다.
- 내부적으로 Kelly가 쓰는 `changeFact`, `savePage`, `link`를 그대로 거칩니다(검색 색인도 같이 갱신).

**dashboard가 쓸 수 있는 것은 이것뿐**: `GET /status`, `GET /graph/view`, `GET /page?ref=`, `GET /facts/:id`, 위 네 고치기. 원본(`/raw*`), 검색·회상, 프로필, 타임라인, 변경 기록, 일반 쓰기(`POST /pages`, `/facts`, `/links`, `/activities`), `purge`, 운영자 경로는 모두 403(본문을 읽기 전에 거절). 본문은 64KB까지.

## 구성과 보안

- 네트워크: `knowledge-internal`(broker, school과), `knowledge-egress`(이 PC의 Ollama, `host.docker.internal:11434`), `knowledge-dashboard`(dashboard와만, `internal: true` = 인터넷으로 나갈 길 없음).
- 호출자: `KNOWLEDGE_CLIENTS`(hermes-broker)에 compose 파일마다 `KNOWLEDGE_CLIENTS_<이름>`으로 더합니다(운영자, school, dashboard). 열쇠 하나 = 호출자 하나, 경로 허용 목록은 `src/api.ts`의 `CLIENT_ROUTES`. **school**은 원본 추가(`POST /raw`, `source: school`)와 `/status`만 할 수 있습니다(기록상 actor `system`). 학교 항목은 `externalId: school:<서비스>:<id>`로 한 번만 저장됩니다. **dashboard**는 위 "대시보드 그래프 페이지"의 경로만(actor `dashboard`).
- `이름?=/열쇠파일`은 선택 호출자입니다: 열쇠 파일이 아직 없으면 그 호출자만 빠지고(접근 불가, 경고 로그) 서비스는 뜹니다. 파일이 있는데 짧거나 공백이 있으면 예전처럼 멈춥니다. dashboard가 이렇게 들어가 있습니다(Compose는 없는 secret 파일에 경고만 하고 컨테이너를 만들기 때문).
- **저장 위치 (모두 D:)**: 원본 파일은 `data/knowledge/blobs/<sha256>.<확장자>`(호스트 폴더), DB는 `knowledge-data` 볼륨(Docker Desktop의 디스크 이미지 위치를 D:로 둬야 D:에 있음), 가져올 자료는 `data/knowledge-inbox/`.
- Hermes의 첨부 폴더(`data/hermes/cache/documents`)만 읽기 전용으로 마운트합니다. Hermes의 다른 파일(.env, auth.json 등)은 보이지 않습니다. 첨부 폴더가 Hermes 사용자 전용(0700)이라 이 서비스도 같은 uid 10000으로 돕니다(root 아님).
- 같은 내용의 파일은 원본을 한 번만 저장합니다(채팅 첨부와 가져오기 사이에도).
- 읽기 전용 루트 파일시스템, 권한 전부 제거, no-new-privileges.

## 설정

```powershell
node services\knowledge\scripts\init-secrets.mjs      # knowledge-broker.key, knowledge-operator.key, knowledge-dashboard.key (값은 출력 안 함, 있으면 그대로 둠)
docker compose @F up -d --build --no-deps knowledge hermes-broker hermes
```

`data/hermes/config.yaml`의 `memory:` 아래에 `provider: personal-ai-knowledge`가 있어야 합니다. 확인: `docker exec personal_ai-hermes-1 hermes memory status`.

## 대량 가져오기 (운영자)

`compose.knowledge-operator.yaml`을 compose 파일 목록에 넣은 동안에만 열립니다.

```powershell
$F += '-f','compose.knowledge-operator.yaml'
docker compose @F up -d --no-deps knowledge
# 1) 자료를 data\knowledge-inbox\ 에 넣고 (폴더, zip, ChatGPT/Claude 내보내기 zip 그대로)
docker compose @F --profile tools run --rm knowledge-importer scan            # 전체
docker compose @F --profile tools run --rm knowledge-importer scan courses\STA301 --dry-run
# 2) 운영자가 정해진 명령으로 정리
node services\knowledge\scripts\kb.mjs help
```

- 가져오기(`services/knowledge-importer`): 파일마다 해시 → 이미 있으면 건너뜀(다시 돌려도 이어서 진행) → 원본을 blob 폴더에 복사 → 텍스트 추출(PDF, DOCX, PPTX 슬라이드·노트, XLSX, ipynb, HTML, 코드·텍스트) → 등록. zip은 안의 파일을 하나씩. 이미지·음성·영상은 로컬 처리 대기(`pending`)로 원본만 보관.
- ChatGPT/Claude 내보내기(`conversations.json`): 대화 하나 = 원본 1건(`chatgpt-conversation`, `claude-conversation`), Claude 프로젝트 문서도 1건씩. 내보내기 파일 자체도 원본으로 보관. 메모리 항목은 바로 사실로 넣지 않고 Claude Code가 확인해서 넣습니다.
- `kb.mjs`: `search`, `page`, `pages`, `facts`, `timeline`, `raw-list`, `raw`, `page-save`, `fact-add`, `fact-change`, `link`, `activity-add`, `activity-change`, `note`, `purge`(`--yes` 필요), `changes`. 본문은 `--json` 또는 `--file`(배열이면 항목마다 한 번).
- 끝나면 `compose.knowledge-operator.yaml`을 빼고 `up -d --no-deps knowledge`로 닫습니다.

## 매일 밤 지식 정리와 활동 기록

Toronto 현지 시각 매일 00:15에 지난 날을 정리한다. 일요일이 지난 뒤에는 월~일 주간 보고서도 만든다. 서비스가 멈춰 있던 경우 최근 7일 안의 빠진 날짜를 이어서 정리한다. 최초 실행은 마지막으로 마감된 하루부터 시작한다. `KNOWLEDGE_NIGHTLY_AT`는 `HH:MM` 또는 `off`를 받는다.

- Kelly가 이미 저장한 활동을 사용한다. 추가로 주인 대화와 메모에서 `오늘 CSC301 45분 공부했어`, `활동: 어제 30분 운동`처럼 실제로 했다고 보고한 작업을 기록한다. 시간은 보고한 만큼만 넣고, 관련 과목 문서가 있으면 연결한다. 가까운 시점에 Kelly가 같은 활동을 이미 기록했다면 중복을 줄인다.
- `사실 [CSC301]: 시험은 강의실에서 본다`처럼 명시한 사실을 기존 문서에 연결한다. 주제 생략 시 `me`에 기록한다. 생성한 활동과 사실에는 원본 ID가 남는다.
- Kelly에게 어제 지식 정리나 지난주 활동 요약을 요청할 수 있다. `personal_ai_knowledge`의 `review`가 보고서를 연다. 상세 내용은 현재 활동·사실에서 계산하므로 이후에 수정하거나 숨긴 내용도 반영된다.
- 이미지와 강의 음성·영상은 별도 로컬 처리 서비스에서 OCR 또는 받아쓰기를 하고 같은 원본과 연결한다. [형식, 모델 설치, 검증](../knowledge-media/README.md)

## 이후 후보

- 판만 다른 파일 묶기와 숙련도 모델(`docs/knowledge/LEARNING_MODEL.md`).

## 테스트

```powershell
cd services\knowledge; npm ci; npm run build; npm test
```

Docker 빌드에서도 테스트가 돌고, 하나라도 실패하면 이미지가 만들어지지 않습니다.
