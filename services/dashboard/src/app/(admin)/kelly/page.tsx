import { AutoRefresh } from '@/components/client';
import { en } from '@/i18n';
import { parseQuery } from '@/lib/kelly';
import { kellyTurnsDir, readKellyTurns } from '@/lib/kelly-server';
import { requireSession } from '@/lib/server';
import s from './kelly.module.css';
import { KellyView } from './view';

export const dynamic = 'force-dynamic';

/**
 * Kelly's record, read-only: for each message what Kelly understood, called, was stopped at and
 * really changed. The files are written by the Hermes plugin (turn_log.py) and mounted read-only.
 */
export default async function Kelly({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  await requireSession();
  const [sp, read] = await Promise.all([searchParams, readKellyTurns()]);
  const t = en;
  const k = t.kelly;
  return (
    <div className={s.page}>
      <div className={s.header}>
        <h1>{k.title}</h1>
        <AutoRefresh seconds={30} />
      </div>
      {read.ok ? (
        <KellyView t={t} turns={read.turns} query={parseQuery(sp)} skippedLines={read.skippedLines} olderThan={read.olderThan} />
      ) : (
        <section className="card">
          <p>{read.code === 'missing' ? k.missing : k.unreadable}</p>
          <p className="muted">{k.dir(kellyTurnsDir())}</p>
        </section>
      )}
    </div>
  );
}
