import assert from 'node:assert/strict';
import { mkdtempSync } from 'node:fs';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, describe, it } from 'node:test';
import { createApi } from './api.js';
import { openDatabase } from './db.js';
import { Knowledge } from './knowledge.js';

type Call = (method: string, path: string, body?: unknown) => Promise<{ ok: boolean; status: number; value: any }>;
type Step = { kind: string; ref: string; skip?: string; body?: Record<string, unknown> };
// The operator script (plain .mjs next to the service, run with node); loaded from dist/../scripts.
const script = (await import(new URL('../scripts/english-apply.mjs', import.meta.url).href)) as {
  parseArgs(argv: string[]): { file: string; apply: boolean; only: string | null; max: number };
  approved(doc: unknown, item: unknown): boolean;
  plan(doc: unknown, read: unknown, opts?: { only?: string }): Promise<Step[]>;
  reader(call: Call): unknown;
  applySteps(steps: Step[], call: Call): Promise<Array<{ ok: boolean; status: number }>>;
};

describe('english-apply (approved rename list through the normal API)', () => {
  const key = 'o'.repeat(40);
  let base = '';
  let close = () => {};
  let kb: Knowledge;
  const ids: Record<string, string> = {};
  before(async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-en-'));
    kb = new Knowledge(openDatabase(join(dir, 'k.db')), { timeZone: 'America/Toronto', blobDir: join(dir, 'blobs'), documentsDir: null, embedder: null, now: () => new Date('2026-11-26T15:00:00Z') });
    kb.savePage({ title: 'Valeurs propres', type: 'topic', summary: 'Racines du polynôme caractéristique', aliases: ['eigenvalues'] }, 'hermes');
    kb.savePage({ title: 'Ami Remi', type: 'person', summary: 'Relit mon CV' }, 'hermes');
    ids.mistake = kb.addFact({ page: 'Valeurs propres', text: 'Test 1 4(b) : justification fausse, 0/2.5', kind: 'mistake', observedOn: '2026-10-15' }, 'hermes').id;
    ids.moved = kb.addFact({ page: 'Valeurs propres', text: 'Vieille phrase' }, 'hermes').id;
    const server = createApi(kb, [{ name: 'operator', key }], { info() {}, warn() {} });
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    close = () => server.close();
  });
  after(() => close());

  const call: Call = async (method, path, body) => {
    const res = await fetch(base + path, { method, headers: { 'X-Knowledge-Key': key, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    return { ok: res.ok, status: res.status, value: await res.json() };
  };
  const doc = () => ({
    reason: 'Stored text in English (2026-11-26)',
    approveAll: false,
    pages: [
      { slug: 'valeurs-propres', before: { title: 'Valeurs propres', summary: 'Racines du polynôme caractéristique' }, after: { title: 'Eigenvalues and Diagonalization', summary: 'Eigenvalues are the roots of the characteristic polynomial' }, addAliases: ['Valeurs propres'], approved: true },
      { slug: 'ami-remi', before: { title: 'Ami Remi', summary: 'Relit mon CV' }, after: { summary: 'A friend who reviews my CV' }, addAliases: ['Remi'], approved: null },
    ],
    facts: [
      { id: ids.mistake, before: 'Test 1 4(b) : justification fausse, 0/2.5', after: 'Test 1 4(b): wrong justification, 0/2.5', approved: true },
      { id: ids.moved, before: 'Autre phrase', after: 'Old sentence', approved: true },   // changed since the proposal
    ],
    activities: [],
  });

  it('parses arguments with a dry run by default', () => {
    assert.deepEqual(script.parseArgs(['p.json']), { file: 'p.json', apply: false, only: null, max: Infinity });
    assert.equal(script.parseArgs(['p.json', '--apply', '--only', 'facts']).apply, true);
    assert.throws(() => script.parseArgs([]), /proposal/);
    assert.throws(() => script.parseArgs(['p.json', '--only', 'raw']), /--only/);
    assert.equal(script.approved({ approveAll: true }, { approved: null }), true);
    assert.equal(script.approved({ approveAll: true }, { approved: false }), false);
    assert.equal(script.approved({ approveAll: false }, { approved: null }), false);
  });

  it('plans only approved, unchanged items and applies them with history kept', async () => {
    const before = kb.changes(200).length;
    const steps = await script.plan(doc(), script.reader(call));
    assert.deepEqual(steps.map((s) => [s.kind, s.skip ?? 'do']), [['page', 'do'], ['page', 'not approved'], ['fact', 'do'], ['fact', 'text changed since the proposal']]);
    assert.equal(kb.changes(200).length, before, 'planning changes nothing');
    const results = await script.applySteps(steps.filter((s) => !s.skip), call);
    assert.ok(results.every((r) => r.ok && r.status === 200));

    const page = kb.getPage('valeurs-propres');
    assert.equal(page.page.slug, 'valeurs-propres');                    // slug kept
    assert.equal(page.page.title, 'Eigenvalues and Diagonalization');
    assert.deepEqual(page.page.aliases, ['eigenvalues', 'Valeurs propres']);  // old title is an alias
    assert.equal(kb.findPage('Valeurs propres')?.slug, 'valeurs-propres');
    const fact = page.facts.find((f) => f.text.startsWith('Test 1'))!;
    assert.deepEqual([fact.text, fact.kind, fact.observedOn], ['Test 1 4(b): wrong justification, 0/2.5', 'mistake', '2026-10-15']);
    assert.equal(kb.factDetail(ids.mistake).status, 'superseded');      // the old fact stays in history
    const logged = kb.changes(200).slice(0, kb.changes(200).length - before);
    assert.deepEqual(logged.map((c) => [c.actor, c.action]).sort(), [['operator', 'supersede'], ['operator', 'update']]);
    assert.ok(logged.every((c) => /2026-11-26/.test(JSON.stringify(c.detail))));

    const again = await script.plan(doc(), script.reader(call));                  // idempotent
    assert.deepEqual(again.map((s) => s.skip), ['already done', 'not approved', 'fact is superseded', 'text changed since the proposal']);
  });

  it('refuses a new title that already names another page', async () => {
    kb.savePage({ title: 'Linear Algebra', type: 'course' }, 'hermes');
    const steps = await script.plan({ approveAll: true, pages: [{ slug: 'ami-remi', before: { title: 'Ami Remi' }, after: { title: 'Linear Algebra' } }] }, script.reader(call));
    assert.match(steps[0].skip ?? '', /already names linear-algebra/);
  });
});
