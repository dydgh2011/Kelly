# kelly-test: a practice Kelly

Tests how Kelly handles the schedule without touching the real calendar. The tests and the expected results are in `cases.py`.

**Files left out:** the tests (`cases.py`, `test_cases.py`), the practice calendar (`base.py`) and the replay (`replay.py`) were made from a private schedule and are not included. What is here is the framework; `build` and `run` need those files. An anonymized list of the scenarios is in [SCENARIOS.md](SCENARIOS.md).

## What is real and what is not

| Used as it is | Replaced (`lab/`) |
|---|---|
| planner, hermes-broker, knowledge and Hermes images (`personal_ai-*:local`) | Google Calendar, mail and school, Discord messages: `fake.mjs` |
| Hermes plugins and skills (the code in this repository now), `SOUL.md`, `config.yaml` | the clock: `clock.c` (the same time in every container) |
| the model `gpt-5.4-mini` (llm-gateway alias `kelly`) | helper models such as the one for titles (`kelly-aux`): `llm.mjs` answers "ok" |

- `kelly.py` does exactly what the Discord gateway does (platform, tool list, the time in front of a message). The Discord screen itself is not tested.
- The knowledge store is a copy that ends before the test day, because later conversations hold the test sentences and their answers.
- Data is kept in memory only and starts over with every test. Only results stay, in `data/kelly-test/runs/` (not in git).

## Isolation

It is a separate Compose project, `kelly_test`: no host ports, Discord token, Google token or real volumes, and its networks are `internal`. There is one connection to the real stack: the `llm` container passes model calls on to the real llm-gateway. `run.py check` verifies this.

## Usage

```powershell
python services/kelly-test/run.py build
python services/kelly-test/run.py up
python services/kelly-test/run.py check
python services/kelly-test/run.py run core --name core-1
python services/kelly-test/run.py run 5,W1 --times 3 --name try
python services/kelly-test/run.py report core-1
python services/kelly-test/run.py down
```

- `build` makes copies of the real planner database and the knowledge backup (`scripts\stack.ps1 backup knowledge`). The Google token is not copied.
- After a change to a plugin or a skill, `run` again is enough. After a change to the planner, build its image first.
- The daily limit is 1.2 million tokens (`KT_TOKENS_PER_DAY`). When it is used up the run stops, and the same command continues the next day.
- The new schedule structure (V2) is on by default. For the old one set `KT_V2=0` and run `up` again. The switch of the real Kelly is separate.
- A result from another model is marked "invalid" and not counted.
- After a change to the scoring rules, `report` scores the saved runs again.

## With Codex

Runs the same tests with a Codex login instead of the free quota. The login exists only in the `codex` container of `kelly_test`; neither the practice Kelly nor the real stack can reach that container (`run.py check`).

```powershell
python services/kelly-test/run.py login
python services/kelly-test/run.py models
python services/kelly-test/run.py run core --codex gpt-6-luna --name codex-1
python services/kelly-test/run.py logout
```

- There is no daily limit of our own for Codex. At Codex's own limit (HTTP 429) the run stops, and the same command continues it. `KT_CODEX_TOKENS_PER_DAY` sets a limit when one is needed.
- The reasoning effort is the lowest the model offers. When the model differs from the real Kelly's, do the final check with the real one.

## Replay without a model

```powershell
python services/kelly-test/replay.py
python services/kelly-test/replay.py 5e,15e,H3
```

`replay.py` takes the commands a model would choose, including wrong ones that really happened, and shows how the code handles them with the real planner. It uses no tokens and takes about 6 seconds per test. `x…` are extra situations (undo, a late "yes", an invented time). Whether a model understands the words can only be seen with `run.py`. Results go to `data/kelly-test/runs/replay/`. Never run it together with `run.py`: both use the same practice planner.

## A whole week in one conversation

Starting from an empty calendar (`calendar-empty.json`), a test enters a week and then removes, moves, overlaps and undoes items in the same conversation. After every message the whole calendar is compared with what it should be (`follow` in `cases.py`).

- New tests are written in small groups and **before they are run for the first time.** Only the first result counts as skill with new wording; passing again after a fix only shows that the fix works.
- A real run can be replayed without a model: `python replay.py en-h/H27-1` (run/test-number). The commands the model sent then go through the code of today. Only the **first call of each message** is replayed, so steps with two calls need a run with a model.
