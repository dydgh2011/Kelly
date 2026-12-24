import 'server-only';
import { readdir, readFile, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { buildTurns, parseLine, type KellyTurn } from './kelly';

/** Only the record folder of Hermes's data is mounted, read-only (compose.dashboard.yaml). */
export function kellyTurnsDir(): string {
  return process.env.KELLY_TURNS_DIR?.trim() || '/var/lib/kelly-turns';
}

/** Read per page view, newest days first. The files themselves are never shortened. */
const MAX_BYTES = 12 * 1024 * 1024;
const FILE = /^(?:backfill-)?(\d{4}-\d{2}-\d{2})\.jsonl$/;

export type KellyRead =
  | { ok: true; turns: KellyTurn[]; skippedLines: number; olderThan: string | null }
  | { ok: false; code: 'missing' | 'unreadable' };

export async function readKellyTurns(dir = kellyTurnsDir(), maxBytes = MAX_BYTES): Promise<KellyRead> {
  try {
    const files = (await readdir(dir))
      .map((name) => ({ name, day: FILE.exec(name)?.[1] }))
      .filter((f): f is { name: string; day: string } => Boolean(f.day))
      .sort((a, b) => b.day.localeCompare(a.day) || a.name.localeCompare(b.name));
    if (!files.length) return { ok: false, code: 'missing' };
    const records = [];
    let left = maxBytes;
    let skippedLines = 0;
    let olderThan: string | null = null;
    for (const [i, file] of files.entries()) {
      const path = join(dir, file.name);
      left -= (await stat(path)).size;
      if (left < 0 && i > 0) {
        olderThan = files[i - 1]!.day;
        break;
      }
      for (const line of (await readFile(path, 'utf8')).split('\n')) {
        if (!line.trim()) continue;
        const record = parseLine(line);
        if (record) records.push(record);
        else skippedLines += 1;
      }
    }
    return { ok: true, turns: buildTurns(records), skippedLines, olderThan };
  } catch (err) {
    const code = (err as NodeJS.ErrnoException)?.code;
    return { ok: false, code: code === 'ENOENT' || code === 'ENOTDIR' ? 'missing' : 'unreadable' };
  }
}
