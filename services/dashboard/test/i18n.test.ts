import { NextRequest } from 'next/server';
import { describe, expect, it } from 'vitest';
import { en } from '@/i18n';
import { fmtDateTime, fmtNumber } from '@/i18n/format';
import { since } from '@/lib/diff';
import { proxy } from '@/proxy';

/** Every leaf path of a dictionary, with "fn" for functions (TypeScript checks the rest). */
function shape(value: unknown, path = ''): string[] {
  if (typeof value === 'function') return [`${path}:fn`];
  if (Array.isArray(value)) return value.flatMap((v, i) => shape(v, `${path}[${i}]`));
  if (value && typeof value === 'object') return Object.entries(value).flatMap(([k, v]) => shape(v, path ? `${path}.${k}` : k));
  return [`${path}:${typeof value}`];
}

describe('texts', () => {
  it('has no empty text and only English letters', () => {
    const strings = shape(en).filter((p) => p.endsWith(':string')).map((p) => p.split(':')[0]!);
    const at = (p: string) => p.split(/[.[\]]/).filter(Boolean).reduce<unknown>((o, k) => (o as Record<string, unknown>)[k], en) as string;
    expect(strings.length).toBeGreaterThan(300);
    expect(strings.filter((p) => at(p) === '')).toEqual([]);
    expect(strings.filter((p) => /[^\P{L}\p{Script=Latin}]/u.test(at(p)))).toEqual([]);
  });

  it('formats dates and numbers with one locale', () => {
    expect(fmtNumber(en, 12345)).toBe('12,345');
    expect(fmtDateTime(en, '2026-11-26T12:00:00Z', { timeZone: 'UTC', month: 'long', day: 'numeric' })).toBe('November 26');
    expect(since(new Date(Date.now() - 5 * 60_000).toISOString(), en)).toBe(en.common.minutesAgo(5));
  });

  it('sends a logged-out form post to the login page with a notice', () => {
    const req = new NextRequest('http://127.0.0.1:8710/api/tasks/x/cancel', { method: 'POST' });
    expect(decodeURIComponent(proxy(req).headers.get('location') ?? '')).toContain(en.flash.sessionExpired);
  });
});
