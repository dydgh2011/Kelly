# codex-login

Kelly의 기본 모델(주인의 ChatGPT 구독, Codex)로 가는 다리입니다. **주인의 Codex 로그인을 가진 유일한 컨테이너**이고, 로그인은 볼륨 `codex-login`에만 있습니다.

- 부르는 곳: `llm-gateway`만 (`codex-link`, internal). Kelly(hermes)는 이 컨테이너에 닿지 못합니다.
- 나가는 곳: `codex-login-egress` (chatgpt.com, auth.openai.com). 이 컨테이너 전용입니다.
- 이미지: Hermes 이미지를 그대로 씁니다. 번역과 로그인 갱신은 Hermes의 Codex 클라이언트가 합니다. 로그는 오류 종류만 남기고 대화 내용은 남기지 않습니다.
- 끊긴 연결은 한 번 더 시도합니다. 구독 한도(429)면 언제 풀리는지 `Retry-After`로 알려 주고, 게이트웨이가 그때까지 예비 모델을 씁니다.
- 연습 스택(`services/kelly-test`)도 같은 `bridge.py`를 쓰지만 로그인 볼륨은 따로입니다.

## 로그인 (주인이 직접)

```powershell
docker exec -it personal_ai-codex-login-1 /opt/hermes/.venv/bin/hermes auth add openai-codex --type oauth --no-browser
```

화면에 나온 주소를 브라우저로 열고 코드를 입력합니다. 코드나 토큰을 채팅에 붙여 넣지 않습니다.

## 끄기

`compose.llm.yaml`에서 `LLM_CODEX_URL` 줄을 지우고 `scripts\stack.ps1 rebuild llm-gateway`. Kelly는 전처럼 무료 모델을 씁니다.

## 테스트

```powershell
docker run --rm --network none -e HERMES_HOME=/tmp -e PYTHONPATH=/opt/hermes:/opt/hermes/.venv/lib/python3.14/site-packages -v "${PWD}\services\codex-login:/src:ro" --entrypoint /opt/hermes/.venv/bin/python personal_ai-hermes:local -B -P -m unittest discover -s /src/tests
```
