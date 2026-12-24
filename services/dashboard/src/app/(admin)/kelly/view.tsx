import Link from 'next/link';
import type { Dict } from '@/i18n';
import { fmtDateTime } from '@/i18n/format';
import { hrefOf, isRemoval, selectTurns, type Cause, type KellyQuery, type KellyStep, type KellyTurn, type Outcome, type Show, type StepStatus } from '@/lib/kelly';
import s from './kelly.module.css';

const ZONE = 'America/Toronto';
const OUTCOME_TONE: Record<Outcome, string> = {
  opposite: 'bad', mismatch: 'bad', partial: 'warn', changed: 'ok', blocked: 'warn', failed: 'bad', asked: 'info', unchanged: 'muted', unknown: 'muted', incomplete: 'bad', answered: 'muted',
};
const STATUS_TONE: Record<StepStatus, string> = {
  changed: 'ok', unchanged: 'muted', preview: 'info', needs_answer: 'info', blocked: 'warn', failed: 'bad', read: 'muted', unknown: 'muted',
};

const whyText = (t: Dict, code: string) => t.kelly.why[code] ?? t.kelly.whyOther(code);

const toolName = (t: Dict, tool: string) => t.kelly.tools[tool] ?? tool;

/** One plain sentence or two about why it went wrong; code picks it from the record. */
export function causeText(t: Dict, c: Cause): string {
  const k = t.kelly;
  const action = k.actions[c.action] ?? (c.action || toolName(t, c.tool));
  return k.cause[c.code]({ action, item: c.target ?? k.causeItem, tool: toolName(t, c.tool), why: c.why ? whyText(t, c.why) : '' });
}

/** The one line under a message in the list: what changed, else why it did not. */
export function gist(t: Dict, turn: KellyTurn): string {
  const first = turn.changes[0];
  if (first) return `${toolName(t, first.tool)}: ${first.line}` + (turn.changes.length > 1 ? ` +${turn.changes.length - 1}` : '');
  const cause = turn.causes.find((c) => c.code !== 'saidDone');
  if (cause) return causeText(t, cause);
  const stopped = turn.steps.filter((x) => x.why && x.write).at(-1);
  if (stopped?.why) return whyText(t, stopped.why);
  return turn.outcome === 'answered' ? '' : t.kelly.outcomeHelp[turn.outcome];
}

function Changes({ lines, tools }: { lines: string[]; tools?: string[] }) {
  return (
    <ul className={s.changes}>
      {lines.map((line, i) => <li key={i} className={isRemoval(line) ? s.removal : undefined}>{tools && <b>{tools[i]}: </b>}{line}</li>)}
    </ul>
  );
}

function Step({ t, step }: { t: Dict; step: KellyStep }) {
  const k = t.kelly;
  return (
    <li className={s.step}>
      <div className={s.stepHead}>
        <strong>{toolName(t, step.tool)}{step.action && ` · ${k.actions[step.action] ?? step.action}`}</strong>
        <span className={`badge ${STATUS_TONE[step.status]}`}>{k.status[step.status]}</span>
      </div>
      {step.why && <p className={s.why}>{whyText(t, step.why)}</p>}
      {step.changes.length > 0 && <Changes lines={step.changes} />}
      <details className={s.more} open={step.write && (step.status !== 'changed' || step.changes.some(isRemoval))}>
        <summary>{step.args.length ? k.args : k.noArgs}</summary>
        {step.args.length > 0 && (
          <dl className={s.args}>
            {step.args.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
          </dl>
        )}
        <p className={s.code}>{step.tool}{step.action && ` ${step.action}`}</p>
      </details>
      {step.message && <details className={s.more}><summary>{k.original}</summary><pre className="block">{step.message}</pre></details>}
      {step.display && step.status !== 'changed' && (
        <details className={s.more} open={step.tool === 'clarify'}><summary>{k.result}</summary><pre className="block">{step.display}</pre></details>
      )}
    </li>
  );
}

function Turn({ t, turn }: { t: Dict; turn: KellyTurn }) {
  const k = t.kelly;
  const line = gist(t, turn);
  const text = turn.text === null ? k.hiddenText : turn.text || k.noText;
  return (
    <details className={s.turn} name="kelly-turn">
      <summary>
        <span className={s.meta}>
          <time dateTime={turn.at}>{fmtDateTime(t, turn.at, { timeZone: ZONE, hour: '2-digit', minute: '2-digit', hour12: false })}</time>
          <span className={`badge ${OUTCOME_TONE[turn.outcome]}`}>{k.outcome[turn.outcome]}</span>
          {turn.removed > 0 && <span className="badge bad">{k.removed(turn.removed)}</span>}
          {turn.platform !== 'discord' && <span className="muted">{turn.platform}</span>}
        </span>
        <span className={s.said}>{text}</span>
        {line && <span className={s.gist}>{line}</span>}
      </summary>
      <div className={s.body}>
        <div className={`${s.verdict} ${s[OUTCOME_TONE[turn.outcome]] ?? ''}`}>
          <p>{k.outcomeHelp[turn.outcome]}</p>
          {turn.causes.length > 0 && (
            <>
              <h3>{k.causeTitle}</h3>
              <ul>{turn.causes.map((c, i) => <li key={i}>{causeText(t, c)}</li>)}</ul>
            </>
          )}
        </div>
        <h3>{k.owner}</h3>
        <p className={s.quote}>{text}</p>
        <h3>{k.did}</h3>
        {turn.steps.length ? <ol className={s.steps}>{turn.steps.map((step, i) => <Step key={i} t={t} step={step} />)}</ol> : <p className="muted">{k.didNothing}</p>}
        <h3>{k.real}</h3>
        {turn.changes.length ? <Changes lines={turn.changes.map((c) => c.line)} tools={turn.changes.map((c) => toolName(t, c.tool))} /> : <p className="muted">{turn.outcome === 'unknown' ? k.outcomeHelp.unknown : k.realNone}</p>}
        <h3>{k.answer}</h3>
        {turn.answer ? <p className={s.quote}>{turn.answer}</p> : <p className="muted">{k.noAnswer}</p>}
        {turn.model && <p className={s.code}>{k.model(turn.model)}</p>}
      </div>
    </details>
  );
}

export function KellyView({ t, turns, query, skippedLines, olderThan }: {
  t: Dict; turns: KellyTurn[]; query: KellyQuery; skippedLines: number; olderThan: string | null;
}) {
  const k = t.kelly;
  const found = selectTurns(turns, query);
  const days: Array<{ day: string; turns: KellyTurn[] }> = [];
  for (const turn of found.turns) {
    const day = fmtDateTime(t, turn.at, { timeZone: ZONE, year: 'numeric', month: 'long', day: 'numeric', weekday: 'short' });
    if (days.at(-1)?.day === day) days.at(-1)!.turns.push(turn);
    else days.push({ day, turns: [turn] });
  }
  return (
    <>
      <p className="muted">{k.intro}</p>
      <nav className={s.filters} aria-label={k.filterAria}>
        {(['all', 'problems', 'changed'] as Show[]).map((show) => (
          <Link key={show} href={hrefOf(query, { show })} aria-current={query.show === show ? 'page' : undefined}>{k.show[show]} <b>{found.counts[show]}</b></Link>
        ))}
        <Link href={hrefOf(query, { everywhere: !query.everywhere })} className={s.scope}>{query.everywhere ? k.onlyMine : k.everywhere}</Link>
      </nav>
      {skippedLines > 0 && <p className="warning">{k.skipped(skippedLines)}</p>}
      {!days.length && <p className="card">{k.none}</p>}
      {days.map(({ day, turns: list }) => (
        <section key={list[0]!.id} className={s.day}>
          <h2>{day}</h2>
          {list.map((turn) => <Turn key={turn.id} t={t} turn={turn} />)}
        </section>
      ))}
      {found.pages > 1 && (
        <nav className={s.pager}>
          {found.page > 1 && <Link href={hrefOf(query, { page: found.page - 1 })}>← {k.newer}</Link>}
          <span className="muted">{k.pageOf(found.page, found.pages)}</span>
          {found.page < found.pages && <Link href={hrefOf(query, { page: found.page + 1 })}>{k.olderPage} →</Link>}
        </nav>
      )}
      {olderThan && <p className="muted">{k.older(olderThan)}</p>}
    </>
  );
}
