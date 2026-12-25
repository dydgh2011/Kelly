<p align="center">
  <a href="docs/kelly-logo.svg"><img src="docs/kelly-banner.svg" width="100%" alt="Kelly — Your personal AI operating system."></a>
</p>

<p align="center">
  <strong>Kelly is a self-hosted AI assistant for planning your day, tracking your studies and reviewing code.</strong>
</p>

<p align="center">
  <a href="#a-day-with-kelly">Walkthrough</a> ·
  <a href="#try-the-planner">Quick start</a> ·
  <a href="#inside-the-stack">Architecture</a>
</p>

## A day with Kelly

Your lab runs half an hour late. You still have a fixed class this afternoon. Instead of rebuilding your calendar by hand, you message **Kelly**, the Discord assistant.

> Lab finished at 2:30, thirty minutes late. I got through four of six problems. Move my study block to the next free hour and keep my 4 PM class.

Here’s the intended flow for that request.

| Step | What happens |
| --- | --- |
| Record the delay | The planner keeps the original estimate alongside the actual finish time, progress and notes. A correction adds a new record. |
| Find a slot | Scheduling code checks fixed events and deadlines. In this example, 2:30–3:30 PM fits before class. |
| Follow the calendar | Confirmed blocks appear on the dedicated **Kelly** calendar in Google Calendar. If you move a block there, the planner follows your edit. |

Over time, those reports give you a way to compare estimates with your actual pace. A block ending on the calendar alone doesn't count as work completed.

> [!NOTE]
> This is a personal deployment under active development. The example illustrates the workflow. Conversational rescheduling and multi-day planning are still being tested.


## Try the planner

The scheduling engine runs without a language model. With **Node.js 22.13+** and npm, run its tests from a fresh checkout. No Discord account, Google credentials or Docker stack required.

```powershell
cd services\planner
npm ci
npm run build
npm test
```

Start with the [scheduling code](services/planner/src/schedule.ts) and [test cases](services/planner/src/planner.test.ts) to see how the planner handles deadlines, short gaps and work already in progress.

See the [anonymized test scenarios](services/kelly-test/SCENARIOS.md) used to check scheduling in conversation.

## Inside the stack

Kelly runs on [Hermes](services/hermes-integration/README.md). The [broker](services/hermes-broker/README.md) checks each tool request against permitted operations and supplies credentials for the destination service. The [dashboard](services/dashboard/README.md) has its own server so Controller credentials stay out of the browser.

| Area | What you can do | Explore |
| --- | --- | --- |
| Planning | Turn tasks into time blocks and get daily briefings and reminders in Discord. | [Planner](services/planner/README.md) · [Notifier](services/notifier/README.md) |
| Knowledge | Trace a fact back to a note, attachment or school announcement and keep earlier versions. | [Knowledge](services/knowledge/README.md) · [School](services/school/README.md) |
| Learning | Collect ideas, define goals and compare versions of a study roadmap. | [Learning](services/learning/README.md) |
| Coding | Delegate work to Claude or Codex, review the diff and require passing tests and separate approval before publishing. | [Controller](services/controller/README.md) · [Worker](services/worker/README.md) · [Test runner](services/test-runner/README.md) |
| Operations | Inspect service connections and track model usage. | [Service map](services/service-map/README.md) · [LLM gateway](services/llm-gateway/README.md) |


## Running the full system

The current installation uses **Windows, Docker Desktop with WSL2, and PowerShell**. A fresh clone lacks the private configuration, account authorizations and persistent data. The [stack helper](scripts/stack.ps1) combines the Compose files and restricts changes to the original checkout at `D:\personal_ai`.

On an already configured host, run these read-only checks from the repository root.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 ps
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 unhealthy
```

Open the [local dashboard](http://127.0.0.1:8710) on the host using the default port. Avoid starting another Compose project from a worktree. It can create separate volumes and connect a second Discord bot.

**Data boundaries.** The stack runs on your machine. Discord, Google Calendar and configured model providers receive data for their respective operations. Keep `secrets/`, `data/` and `workspaces/` private.

## Project history

Development began in October 2026. I re-created this repository in December 2026 because the original history contained personal information, so earlier commits are not shown.

I defined the features, tested Kelly in daily use and decided what to fix. AI coding agents wrote most of the code.

No open-source license has been declared for this repository.
