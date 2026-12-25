import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, describe, it } from 'node:test';
import { createApi } from './api.js';
import { openDatabase } from './db.js';
import { normalize, type Embedder } from './embed.js';
import { Knowledge } from './knowledge.js';
import { chunk, ftsQuery, queryWords, slugify } from './text.js';

/** Bag-of-words vectors; "exercise" and "gym" count as the same word so meaning-only matches can be tested. */
function fakeEmbedder(): Embedder & { calls: number } {
  const synonyms: Record<string, string> = { exercise: 'gym', workout: 'gym' };
  return {
    model: 'fake',
    calls: 0,
    async embed(texts: string[]) {
      this.calls++;
      return texts.map((t) => {
        const v = new Array(1024).fill(0);
        for (const w of queryWords(t)) {
          const word = synonyms[w] ?? w;
          let h = 0;
          for (const c of word) h = (h * 31 + c.charCodeAt(0)) >>> 0;
          v[h % 1024] += 1;
        }
        return normalize(v);
      });
    },
  };
}

function setup(options: { embedder?: Embedder | null; documentsDir?: string | null; now?: () => Date } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'kb-'));
  const db = openDatabase(join(dir, 'k.db'));
  let clock = new Date('2026-11-22T15:00:00Z');
  const kb = new Knowledge(db, {
    timeZone: 'America/Toronto',
    blobDir: join(dir, 'blobs'),
    documentsDir: options.documentsDir === undefined ? null : options.documentsDir,
    embedder: options.embedder === undefined ? null : options.embedder,
    now: options.now ?? (() => clock),
  });
  return { kb, db, dir, tick: (ms: number) => (clock = new Date(clock.getTime() + ms)) };
}

describe('text helpers', () => {
  it('chunks long text with overlap and keeps short text whole', () => {
    assert.deepEqual(chunk('short text'), ['short text']);
    const long = Array.from({ length: 100 }, (_, i) => `Sentence number ${i} about CSC303 heaps.`).join(' ');
    const parts = chunk(long);
    assert.ok(parts.length >= 3);
    assert.ok(parts.every((p) => p.length <= 1200));
  });
  it('makes slugs and keyword queries', () => {
    assert.equal(slugify('CSC303 Résumé Tips!'), 'csc303-résumé-tips');
    assert.deepEqual(queryWords('When is a CSC303 lab? CSC303!'), ['when', 'is', 'csc303', 'lab']);
    assert.equal(ftsQuery('?!'), null);
    assert.equal(ftsQuery('When do I go to the gym?'), '"gym"*'); // filler words would match almost every text
    assert.equal(ftsQuery('who is it'), '"who"* OR "is"* OR "it"*');
  });
});

describe('pages, facts, links', () => {
  it('starts with the owner page and creates, finds and updates pages', () => {
    const { kb } = setup();
    assert.equal(kb.getPage('me').page.type, 'me');
    const created = kb.savePage({ title: 'CSC303 Data Structures', type: 'course', summary: 'Fall term course at Lakeside', aliases: ['csc303', 'DS'] }, 'hermes');
    assert.equal(created.created, true);
    assert.equal(created.page.slug, 'csc303-data-structures');
    assert.equal(kb.findPage('DS')?.title, 'CSC303 Data Structures');
    assert.equal(kb.findPage('csc303 data structures')?.slug, 'csc303-data-structures');
    const updated = kb.savePage({ page: 'csc303', summary: 'A course on heaps and hashing' }, 'hermes');
    assert.equal(updated.created, false);
    assert.equal(updated.page.summary, 'A course on heaps and hashing');
    assert.throws(() => kb.savePage({ title: 'X' }, 'hermes'), /needs title and type/);
    assert.throws(() => kb.savePage({ page: 'me', type: 'topic' }, 'hermes'), /cannot change type/);
    assert.throws(() => kb.savePage({ title: 'Y', type: 'me' }, 'hermes'), /reserved/);
    assert.throws(() => kb.savePage({ title: 'Z', type: 'topic', secret: 1 }, 'hermes'), /Unexpected fields/);
  });

  it('keeps fact history when a fact changes and refuses unknown pages', () => {
    const { kb } = setup();
    kb.savePage({ title: 'Gym', type: 'habit' }, 'hermes');
    const fact = kb.addFact({ page: 'Gym', text: 'Mon, Wed, Fri at 7 am' }, 'hermes');
    assert.equal(kb.addFact({ page: 'Gym', text: 'Mon, Wed, Fri at 7 am' }, 'hermes').duplicate, true);
    const changed = kb.changeFact(fact.id, { text: 'Tue, Thu at 8 pm', reason: 'new term' }, 'hermes');
    const page = kb.getPage('Gym');
    assert.deepEqual(page.facts.map((f) => f.text), ['Tue, Thu at 8 pm']);
    assert.equal(changed.replaced, fact.id);
    assert.ok(kb.changes(10).some((c) => c.action === 'supersede' && (c.detail as { before: string }).before === 'Mon, Wed, Fri at 7 am'));
    kb.changeFact(changed.id, { remove: true, reason: 'stopped' }, 'hermes');
    assert.equal(kb.getPage('Gym').facts.length, 0);
    assert.throws(() => kb.addFact({ page: 'No such page', text: 'x' }, 'hermes'), /No page/);
  });

  it('links pages and builds the graph', () => {
    const { kb } = setup();
    kb.savePage({ title: 'Internship prep', type: 'goal' }, 'hermes');
    kb.savePage({ title: 'CSC303', type: 'course' }, 'hermes');
    assert.equal(kb.link({ from: 'CSC303', to: 'Internship prep', relation: 'goal_of' }, 'hermes').linked, true);
    assert.equal(kb.link({ from: 'CSC303', to: 'Internship prep', relation: 'goal_of' }, 'hermes').duplicate, true);
    assert.throws(() => kb.link({ from: 'CSC303', to: 'CSC303' }, 'hermes'), /itself/);
    assert.throws(() => kb.link({ from: 'CSC303', to: 'Internship prep', relation: 'Bad Rel' }, 'hermes'), /relation/);
    kb.addActivity({ at: '2026-11-21T19:00', minutes: 90, kind: 'study', title: 'heap problems', pages: ['CSC303', 'Internship prep'] }, 'hermes');
    const graph = kb.graph();
    assert.ok(graph.nodes.some((n) => n.id === 'csc303' && n.activities === 1));
    assert.ok(graph.edges.some((e) => e.relation === 'goal_of'));
    assert.ok(graph.edges.some((e) => e.relation === 'done_together'));
    assert.equal(kb.getPage('Internship prep').linkedFrom[0].from.title, 'CSC303');
  });
});

describe('fact kinds', () => {
  it('upgrades an older database: existing facts stay valid and untyped', () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-'));
    const file = join(dir, 'k.db');
    const old = openDatabase(file, { upTo: 2 });
    const ts = '2026-11-01T00:00:00.000Z';
    old.prepare('INSERT INTO pages (id, slug, title, type, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)').run('p1', 'mat301', 'MAT301', 'course', ts, ts);
    old.prepare('INSERT INTO facts (id, page_id, text, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)').run('f1', 'p1', 'Test 1: 27/30 (90%)', 'hermes', ts, ts);
    assert.ok(!(old.prepare('PRAGMA table_info(facts)').all() as Array<{ name: string }>).some((c) => c.name === 'kind'));
    old.close();

    const db = openDatabase(file);
    assert.equal((db.prepare('SELECT version FROM schema_version').get() as { version: number }).version, 4);
    const kb = new Knowledge(db, { timeZone: 'America/Toronto', blobDir: join(dir, 'blobs'), documentsDir: null, embedder: null });
    assert.deepEqual(kb.getPage('MAT301').facts.map((f) => [f.text, f.kind]), [['Test 1: 27/30 (90%)', null]]);
    assert.equal(kb.listFacts(new URLSearchParams('kind=none')).total, 1);
    assert.deepEqual(kb.changeFact('f1', { kind: 'score' }, 'operator'), { id: 'f1', kind: 'score', retyped: true });
    db.close();
    const again = openDatabase(file);   // reopening runs no migration twice
    assert.equal((again.prepare('SELECT version FROM schema_version').get() as { version: number }).version, 4);
    assert.equal((again.prepare('SELECT kind FROM facts WHERE id = ?').get('f1') as { kind: string }).kind, 'score');
    again.close();
  });

  it('stores, validates, keeps and lists kinds', () => {
    const { kb } = setup();
    kb.savePage({ title: 'MAT301', type: 'course' }, 'hermes');
    const score = kb.addFact({ page: 'MAT301', text: 'Test 1: 27/30 (90%)', kind: 'score' }, 'hermes');
    assert.equal(score.kind, 'score');
    const plain = kb.addFact({ page: 'MAT301', text: 'Textbook: Liu notes' }, 'hermes');
    assert.equal(plain.kind, null);
    assert.equal(kb.addFact({ page: 'MAT301', text: 'test 1: 27/30 (90%)', kind: 'other' }, 'hermes').kind, 'score', 'a duplicate keeps its kind');
    assert.throws(() => kb.addFact({ page: 'MAT301', text: 'x', kind: 'grade' }, 'hermes'), /kind must be one of score, mistake/);
    assert.throws(() => kb.addFact({ page: 'MAT301', text: 'x', kind: 3 }, 'hermes'), /kind must be one of/);

    // a kind alone is set in place (same fact id, logged); a new text keeps the kind unless one is given
    assert.deepEqual(kb.changeFact(plain.id, { kind: 'resource' }, 'operator'), { id: plain.id, kind: 'resource', retyped: true });
    assert.deepEqual(kb.changeFact(plain.id, { kind: 'resource' }, 'operator'), { id: plain.id, kind: 'resource', retyped: false });
    assert.ok(kb.changes(5).some((c) => c.action === 'retype' && c.entityId === plain.id && (c.detail as { before: unknown; after: unknown }).after === 'resource'));
    const reworded = kb.changeFact(plain.id, { text: 'Textbook: Liu notes ch. 1-4' }, 'hermes');
    assert.equal(reworded.kind, 'resource');
    const cleared = kb.changeFact(reworded.id!, { text: 'Textbook: Liu notes ch. 1-5', kind: null }, 'hermes');
    assert.equal(cleared.kind, null);
    assert.throws(() => kb.changeFact(score.id, { kind: 'bogus' }, 'hermes'), /kind must be one of/);
    assert.deepEqual(kb.getPage('MAT301').facts.map((f) => [f.text, f.kind]), [['Test 1: 27/30 (90%)', 'score'], ['Textbook: Liu notes ch. 1-5', null]]);

    const byKind = kb.listFacts(new URLSearchParams('kind=score'));
    assert.equal(byKind.total, 1);
    assert.deepEqual(byKind.facts[0].page, { slug: 'mat301', title: 'MAT301', type: 'course' });
    assert.equal(kb.listFacts(new URLSearchParams('kind=none&type=course')).facts[0].text, 'Textbook: Liu notes ch. 1-5');
    assert.equal(kb.listFacts(new URLSearchParams('page=MAT301&limit=1&offset=1')).facts.length, 1);
    assert.throws(() => kb.listFacts(new URLSearchParams('kind=grade')), /kind must be one of/);
    assert.throws(() => kb.listFacts(new URLSearchParams('limit=0')), /limit must be 1-500/);
    assert.throws(() => kb.listFacts(new URLSearchParams('offset=-1')), /offset/);
  });
});

describe('activities', () => {
  it('records, filters, changes and removes activities', () => {
    const { kb } = setup();
    kb.savePage({ title: 'CSC303', type: 'course' }, 'hermes');
    const a = kb.addActivity({ at: '2026-11-20T19:00', minutes: 60, kind: 'study', title: 'chapter 5 review', outcome: '3 problems', feeling: 'hard', pages: ['CSC303'] }, 'hermes');
    kb.addActivity({ at: '2026-11-21', kind: 'chore', title: 'laundry' }, 'hermes');
    assert.equal(kb.timeline(new URLSearchParams({ from: '2026-11-20', to: '2026-11-21' })).activities.length, 2);
    const study = kb.timeline(new URLSearchParams({ page: 'CSC303' }));
    assert.equal(study.totalMinutes, 60);
    assert.deepEqual(study.activities[0].pages, ['CSC303']);
    kb.changeActivity(a.activity.id, { minutes: 90 }, 'hermes');
    assert.equal(kb.timeline(new URLSearchParams({ kind: 'study' })).totalMinutes, 90);
    kb.changeActivity(a.activity.id, { remove: true }, 'hermes');
    assert.equal(kb.timeline(new URLSearchParams({ kind: 'study' })).activities.length, 0);
    assert.throws(() => kb.addActivity({ at: '11/20', title: 'x' }, 'hermes'), /YYYY-MM-DD/);
    assert.throws(() => kb.addActivity({ title: 'x', kind: 'nap' }, 'hermes'), /kind must be/);
    assert.throws(() => kb.addActivity({ title: 'x', pages: ['nothing'] }, 'hermes'), /No page/);
  });
});

describe('raw originals', () => {
  it('stores chat turns once per external id and never changes them', () => {
    const { kb, db } = setup();
    const first = kb.addRaw({ source: 'chat', kind: 'discord-turn', text: 'owner: Did CSC303 chapter 5 today\nkelly: Recorded.', externalId: 'turn:abc' }, 'hermes');
    assert.equal(first.duplicate, false);
    assert.equal(kb.addRaw({ source: 'chat', kind: 'discord-turn', text: 'other', externalId: 'turn:abc' }, 'hermes').duplicate, true);
    assert.throws(() => db.prepare('UPDATE raw_items SET text = ? WHERE id = ?').run('changed', first.id), /immutable/);
    assert.throws(() => db.prepare('DELETE FROM raw_items WHERE id = ?').run(first.id), /immutable/);
    const read = kb.getRaw(first.id, new URLSearchParams({ offset: '7', limit: '100' }));
    assert.ok(read.text.startsWith('Did CSC303'));
    assert.equal(kb.listRaw(new URLSearchParams({ source: 'chat' })).length, 1);
    assert.throws(() => kb.addRaw({ source: 'web', kind: 'x', text: 'y' }, 'hermes'), /source must be/);
    assert.throws(() => kb.addRaw({ source: 'chat', kind: 'xx', text: 'y', externalId: 'bad id' }, 'hermes'), /externalId/);
  });

  it('copies attached documents by hash from the attachment folder only', async () => {
    const docs = mkdtempSync(join(tmpdir(), 'kb-docs-'));
    mkdirSync(join(docs, 'native-inputs', 'aa'), { recursive: true });
    writeFileSync(join(docs, 'native-inputs', 'aa', 'doc_0123456789ab_MAT301.pdf'), '%PDF-1.4 fake');
    writeFileSync(join(docs, 'doc_0123456789ab_MAT301.pdf'), '%PDF-1.4 fake');
    const outside = join(tmpdir(), `kb-outside-${process.pid}.txt`);
    writeFileSync(outside, 'secret');
    const { kb, dir } = setup({ documentsDir: docs });
    const stored = await kb.addDocument({ file: 'doc_0123456789ab_MAT301.pdf', text: 'Term Test 1: Oct 15 (20%)', contentType: 'application/pdf', pageCount: 14 }, 'hermes');
    assert.equal(stored.title, 'MAT301.pdf');
    assert.equal((await kb.addDocument({ file: 'doc_0123456789ab_MAT301.pdf', text: 'again' }, 'hermes')).duplicate, true);
    const raw = kb.getRaw(stored.id, new URLSearchParams());
    assert.equal(raw.storedOriginal, true);
    assert.equal(raw.meta.pageCount, 14);
    for (const name of ['../k.db', '..', join(dir, 'k.db'), 'nope.pdf']) {
      await assert.rejects(() => kb.addDocument({ file: name, text: '' }, 'hermes'), /plain file name|No attached file/);
    }
    try {
      symlinkSync(outside, join(docs, 'doc_0123456789ab_link.txt'));
      await assert.rejects(() => kb.addDocument({ file: 'doc_0123456789ab_link.txt', text: '' }, 'hermes'), /No attached file/);
    } catch (error) {
      if (!['EPERM', 'EACCES'].includes((error as NodeJS.ErrnoException).code ?? '')) throw error;
    }
    rmSync(outside, { force: true });
    await assert.rejects(() => setup().kb.addDocument({ file: 'a.pdf', text: '' }, 'hermes'), /not mounted/);
  });

  it('keeps one original when identical attachments arrive concurrently with different names and extensions', async () => {
    const docs = mkdtempSync(join(tmpdir(), 'kb-duplicate-media-'));
    writeFileSync(join(docs, 'one.png'), 'same image content');
    writeFileSync(join(docs, 'two.jpg'), 'same image content');
    const { kb, dir } = setup({ documentsDir: docs });
    const archived = await Promise.all(
      ['one.png', 'two.jpg'].map((file) => kb.addDocument({ file, text: '' }, 'hermes')),
    );
    assert.equal(archived[0].id, archived[1].id);
    assert.equal(archived.filter((entry) => !entry.duplicate).length, 1);
    assert.equal(readdirSync(join(dir, 'blobs')).length, 1);
  });
});

describe('nightly knowledge review', () => {
  it('uses the closed Toronto day and keeps source-linked completed work and explicit facts once', () => {
    let now = new Date('2026-11-25T05:16:00Z'); // 00:16 Toronto
    const { kb, db } = setup({ now: () => now });
    kb.savePage({ title: 'CSC301', type: 'course' }, 'hermes');
    const raw = kb.addRaw({
      source: 'chat', kind: 'discord-turn', occurredAt: '2026-11-25T04:59:00Z',
      text: 'owner: I studied CSC301 for 45 minutes today\nfact [CSC301]: The exam is in the lecture hall\nI will attend a class tomorrow\n\nkelly: worked out for 60 minutes',
    }, 'hermes');
    kb.addRaw({
      source: 'import', kind: 'text', occurredAt: '2026-11-25T04:00:00Z',
      text: 'activity: workout 90 min\nfact [CSC301]: a line from other material',
    }, 'operator');
    kb.addRaw({
      source: 'chat', kind: 'discord-turn', occurredAt: '2026-11-25T04:10:00Z',
      text: "owner: [The user sent a text document: 'notes.txt'. The file is also saved at: /opt/data/cache/documents/notes.txt]\nactivity: 45 min workout\nfact [CSC301]: a line of the attachment\n\nkelly: I read the file.",
    }, 'hermes');
    const result = kb.runNightlyReview('00:15');
    assert.deepEqual(result, { days: 1, weeks: 1, activities: 1, facts: 1 });
    const timeline = kb.timeline(new URLSearchParams({ from: '2026-11-24', to: '2026-11-24' }));
    assert.equal(timeline.totalMinutes, 45);
    assert.deepEqual(timeline.activities[0].pages, ['CSC301']);
    assert.equal((db.prepare('SELECT source_raw_id FROM activities').get() as { source_raw_id: string }).source_raw_id, raw.id);
    assert.equal(kb.getPage('CSC301').facts[0].text, 'The exam is in the lecture hall');
    const summaries = kb.listRaw(new URLSearchParams({ source: 'system' }));
    const daily = summaries.find((item) => item.kind === 'daily-review')!;
    assert.equal(daily.date, '2026-11-24');
    assert.match(kb.getRaw(daily.id, new URLSearchParams()).text, /activities: 1 · recorded time: 45 min/);
    assert.match(kb.getRaw(daily.id, new URLSearchParams()).text, /Activities\n- 2026-11-24 CSC301 study \(45 min\)/);
    assert.equal(daily.title, 'Daily knowledge review 2026-11-24');
    assert.equal(timeline.activities[0].title, 'CSC301 study');
    assert.deepEqual(kb.runNightlyReview('00:15'), { days: 0, weeks: 0, activities: 0, facts: 0 });
    kb.changeActivity(timeline.activities[0].id, { remove: true }, 'hermes');
    assert.match(kb.getRaw(daily.id, new URLSearchParams()).text, /activities: 0/);
    now = new Date('2026-11-26T05:14:59Z');
    assert.equal(kb.runNightlyReview('00:15').days, 0);
    now = new Date('2026-11-26T05:15:00Z');
    assert.equal(kb.runNightlyReview('00:15').days, 1);
  });

  it('reuses a matching activity Kelly already recorded around the same report', () => {
    let now = new Date('2026-11-25T00:00:00Z');
    const { kb } = setup({ now: () => now });
    kb.addActivity({ kind: 'exercise', title: 'workout', minutes: 25 }, 'hermes');
    kb.addRaw({ source: 'chat', kind: 'discord-turn', text: 'owner: worked out for 25 minutes today\n\nkelly: Recorded.' }, 'hermes');
    now = new Date('2026-11-25T05:16:00Z');
    assert.equal(kb.runNightlyReview('00:15').activities, 0);
    assert.equal(kb.timeline(new URLSearchParams()).activities.length, 1);
    assert.throws(() => kb.addRaw({ source: 'system', kind: 'daily-review', text: 'fake review' }, 'hermes'), /nightly job/);
  });
});

describe('local media extraction', () => {
  it('holds audio while its model is missing and indexes derived OCR without modifying the original', async () => {
    const docs = mkdtempSync(join(tmpdir(), 'kb-media-'));
    const { kb, db } = setup({ documentsDir: docs });
    const png = 'doc_0123456789ab_slide.png';
    const wav = 'doc_0123456789ab_lecture.wav';
    writeFileSync(join(docs, png), 'fixture image');
    writeFileSync(join(docs, wav), 'fixture audio');
    const image = await kb.addDocument({ file: png, text: '' }, 'hermes');
    const audio = await kb.addDocument({ file: wav, text: '' }, 'hermes');
    const job = kb.nextMediaJob(false)!;
    assert.equal(job.id, image.id);
    assert.deepEqual(kb.getRaw(audio.id, new URLSearchParams()).extraction, { method: 'transcription', status: 'waiting_model' });
    kb.finishMediaJob(job, { status: 'complete', text: 'Quicksort lecture' });
    assert.equal((db.prepare('SELECT text FROM raw_items WHERE id = ?').get(image.id) as { text: string }).text, '');
    assert.equal(kb.getRaw(image.id, new URLSearchParams()).text, 'Quicksort lecture');
    assert.equal((await kb.search('Quicksort', { kinds: ['raw'] }))[0].id, image.id);
    assert.equal(kb.nextMediaJob(false), null);
    assert.equal(kb.nextMediaJob(true)?.id, audio.id);
    kb.purge({ target: 'raw', id: image.id, reason: 'remove fixture' }, 'operator');
    assert.equal(db.prepare('SELECT * FROM media_extractions WHERE raw_id = ?').get(image.id), undefined);
    assert.equal((await kb.search('Quicksort', { kinds: ['raw'] })).length, 0);
  });

  it('processes pending importer originals written with schema v3', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-before-media-'));
    const dbFile = join(dir, 'knowledge.db');
    const blobDir = join(dir, 'blobs');
    const before = openDatabase(dbFile, { upTo: 3 });
    const options = { timeZone: 'America/Toronto', blobDir, documentsDir: null, embedder: null };
    let storedId: string;
    try {
      const kb = new Knowledge(before, options);
      const bytes = Buffer.from('fixture old image');
      const sha = createHash('sha256').update(bytes).digest('hex');
      const blob = sha + '.png';
      writeFileSync(join(blobDir, blob), bytes);
      storedId = (await kb.addRawFile({
        sha256: sha, blob, size: bytes.length, title: 'An older page.png', kind: 'image',
        text: '', meta: { extract: 'pending:ocr' },
      }, 'operator')).id;
    } finally {
      before.close();
    }
    const after = openDatabase(dbFile);
    try {
      const migrated = new Knowledge(after, options);
      assert.equal(migrated.nextMediaJob(false)?.id, storedId);
      assert.equal(migrated.getRaw(storedId, new URLSearchParams()).storedOriginal, true);
    } finally {
      after.close();
    }
  });

  it('runs a short clip before a long lecture that arrived earlier', async () => {
    const docs = mkdtempSync(join(tmpdir(), 'kb-media-'));
    const { kb } = setup({ documentsDir: docs });
    writeFileSync(join(docs, 'lecture.mp4'), 'x'.repeat(5000));
    writeFileSync(join(docs, 'voice.m4a'), 'short clip');
    const lecture = await kb.addDocument({ file: 'lecture.mp4', text: '' }, 'hermes');
    const clip = await kb.addDocument({ file: 'voice.m4a', text: '' }, 'hermes');
    const job = kb.nextMediaJob(true)!;
    assert.equal(job.id, clip.id);
    kb.finishMediaJob(job, { status: 'complete', text: 'hello' });
    assert.equal(kb.nextMediaJob(true)?.id, lecture.id);
  });

  it('defers transient extractor failures and keeps permanent failures out of the queue', async () => {
    let now = new Date('2026-11-25T10:00:00Z');
    const docs = mkdtempSync(join(tmpdir(), 'kb-media-'));
    const { kb } = setup({ documentsDir: docs, now: () => now });
    writeFileSync(join(docs, 'fake.mp4'), 'fixture video');
    const video = await kb.addDocument({ file: 'fake.mp4', text: '' }, 'hermes');
    const job = kb.nextMediaJob(true)!;
    kb.finishMediaJob(job, { status: 'failed', code: 'timeout' });
    assert.equal(kb.getRaw(video.id, new URLSearchParams()).extraction?.status, 'retrying');
    assert.equal(kb.nextMediaJob(true), null);
    now = new Date('2026-11-25T10:05:00Z');
    assert.equal(kb.nextMediaJob(true)?.id, video.id);
    kb.finishMediaJob(job, { status: 'failed', code: 'no_audio' });
    assert.deepEqual(kb.getRaw(video.id, new URLSearchParams()).extraction, { method: 'transcription', status: 'failed', code: 'no_audio' });
    assert.equal(kb.nextMediaJob(true), null);
  });
});

describe('search and recall', () => {
  it('finds facts by keyword', async () => {
    const { kb } = setup();
    kb.savePage({ title: 'Gym', type: 'habit' }, 'hermes');
    kb.addFact({ page: 'Gym', text: 'Gym on Mon, Wed, Fri at 7 am' }, 'hermes');
    kb.addRaw({ source: 'chat', kind: 'discord-turn', text: 'Nice weather outside' }, 'hermes');
    const hits = await kb.search('When do I go to the gym?');
    assert.equal(hits[0].page?.title, 'Gym');
    assert.ok(hits.every((h) => h.match === 'keyword'));
    const onlyRaw = await kb.search('weather', { kinds: ['raw'] });
    assert.equal(onlyRaw.length, 1);
    await assert.rejects(kb.search('  '), /q is required/);
  });

  it('adds meaning matches once items are embedded, and recall keeps only clear matches', async () => {
    const embedder = fakeEmbedder();
    const { kb } = setup({ embedder });
    kb.savePage({ title: 'Gym', type: 'habit', summary: 'gym' }, 'hermes');
    kb.addFact({ page: 'Gym', text: 'gym' }, 'hermes');
    kb.savePage({ title: 'Laundry', type: 'habit', summary: 'washer on Sunday' }, 'hermes');
    assert.ok((await kb.embedPending(50)) >= 4);
    assert.equal(await kb.embedPending(50), 0);
    const hits = await kb.search('exercise');
    assert.ok(hits.length >= 1);
    assert.equal(hits[0].page?.title, 'Gym');
    assert.equal(hits[0].match, 'meaning');
    const recall = await kb.recall('exercise');
    assert.ok(recall.count >= 1);
    assert.match(recall.text, /gym/i);
    assert.equal((await kb.recall('quantum black holes')).count, 0);
    assert.equal(kb.stats().embedded, kb.stats().searchItems);
  });

  it('re-embeds an item when its text changes', async () => {
    const { kb } = setup({ embedder: fakeEmbedder() });
    kb.savePage({ title: 'Goals', type: 'goal', summary: 'an internship' }, 'hermes');
    await kb.embedPending(50);
    kb.savePage({ page: 'Goals', summary: 'grad school' }, 'hermes');
    assert.equal(kb.stats().embedded, kb.stats().searchItems - 1);
  });

  it('builds a compact profile for the system prompt', () => {
    const { kb } = setup();
    kb.savePage({ page: 'me', summary: 'Student at Lakeside. Morning person.' }, 'hermes');
    kb.addFact({ page: 'me', text: 'Gets up at 6' }, 'hermes');
    kb.savePage({ title: 'CSC303', type: 'course' }, 'hermes');
    const p = kb.profile(true) as { text: string; pages: string; pageCount: number };
    assert.match(p.text, /Lakeside/);
    assert.match(p.text, /at 6/);
    assert.equal(p.pages, 'course: CSC303');
    assert.equal(p.pageCount, 1);
  });

  it('always puts every preference into the compact profile, beyond the last 12 owner facts', () => {
    const { kb } = setup();
    kb.addFact({ page: 'preferences', text: 'Mail summaries: deadline first' }, 'hermes');
    for (let i = 0; i < 20; i++) kb.addFact({ page: 'me', text: `fact ${i}` }, 'hermes');
    const p = kb.profile(true) as { text: string; pages: string };
    assert.match(p.text, /Owner preferences and feedback/);
    assert.match(p.text, /deadline first/);
    assert.doesNotMatch(p.text, /fact 0\b/); // me facts are still capped
    assert.doesNotMatch(p.pages, /Preferences and feedback/);
    assert.equal(kb.getPage('feedback').page.slug, 'preferences'); // found by alias too
  });
});

describe('default pages, aliases and reported activities', () => {
  it('creates the default pages, found by their aliases too', () => {
    const { kb } = setup();
    assert.equal(kb.getPage('me').page.title, 'Me (owner)');
    const prefs = kb.getPage('preferences').page;
    assert.equal(prefs.title, 'Preferences and feedback');
    assert.match(prefs.summary, /^Preferences and feedback the owner gave/);
    assert.equal(kb.findPage('feedback')?.slug, 'preferences');
    assert.equal(kb.findPage('owner')?.slug, 'me');
  });

  it('finds pages and facts from a question that uses an alias', async () => {
    const { kb } = setup();
    kb.savePage({ title: 'Linear Algebra', type: 'course', aliases: ['MAT301', 'Lin Alg'] }, 'hermes');
    kb.addFact({ page: 'Linear Algebra', text: 'Final exam: 2026-12-16 09:00–12:00, Main Gym A/B', kind: 'exam' }, 'hermes');
    kb.savePage({ title: 'Eigenvalues', type: 'topic', aliases: ['characteristic roots'] }, 'hermes');
    kb.addFact({ page: 'Eigenvalues', text: 'MAT301 Test 1 4(b): wrong justification, lost 2.5/2.5', kind: 'mistake' }, 'hermes');
    kb.savePage({ title: 'Gym', type: 'habit', aliases: ['fitness'] }, 'hermes');
    kb.addFact({ page: 'Gym', text: 'Mon, Wed, Fri at 7 am' }, 'hermes');
    const exam = await kb.search('When is the lin alg final?');
    assert.ok(exam.some((h) => h.kind === 'fact' && /Final exam/.test(h.snippet)), JSON.stringify(exam));
    assert.ok(exam.some((h) => h.kind === 'page' && h.page?.title === 'Linear Algebra'));
    const weak = await kb.search('What did I lose on characteristic roots?');
    assert.ok(weak.some((h) => h.kind === 'fact' && /wrong justification/.test(h.snippet)));
    const recall = await kb.recall('lin alg exam date');
    assert.match(recall.text, /Final exam: 2026-12-16/);
    const old = await kb.search('When is fitness?');
    assert.ok(old.some((h) => h.kind === 'fact' && /at 7 am/.test(h.snippet)));
    assert.equal(kb.findPage('Lin Alg')?.title, 'Linear Algebra');
    // Short Latin names only as whole words: "me"-like aliases do not drag in unrelated pages.
    kb.savePage({ title: 'Artificial Intelligence', type: 'topic', aliases: ['AI'] }, 'hermes');
    assert.ok(!(await kb.search('I said hello')).some((h) => h.page?.title === 'Artificial Intelligence'));
  });

  it('records reported activities with a title, kind and length', () => {
    const now = new Date('2026-11-25T05:16:00Z');
    const { kb } = setup({ now: () => now });
    kb.savePage({ title: 'CSC303', type: 'course' }, 'hermes');
    kb.addRaw({
      source: 'chat', kind: 'discord-turn', occurredAt: '2026-11-24T23:00:00Z',
      text: [
        'owner: I studied CSC303 for 1.5 hours',
        'worked out for half an hour',
        'did laundry',
        'I will study CSC301 tomorrow',
        'Today I reviewed CSC303 chapter 5 for 1 hour and a half',
        'did laundry',
        '',
        'kelly: ok',
      ].join('\n'),
    }, 'hermes');
    kb.runNightlyReview('00:15');
    const acts = kb.timeline(new URLSearchParams({ from: '2026-11-24', to: '2026-11-24' })).activities
      .map((a) => [a.title, a.kind, a.minutes]).sort();
    assert.deepEqual(acts, [
      ['CSC303 chapter 5', 'study', 90],
      ['CSC303 study', 'study', 90],
      ['laundry', 'chore', null], // told twice in one message: the same activity, kept once
      ['workout', 'exercise', 30],
    ].sort());
  });
});

describe('imports and permanent deletion', () => {
  it('registers files an importer put in the blob folder, once per content', async () => {
    const { kb, dir } = setup();
    const bytes = Buffer.from('Chapter 3: conditional probability');
    const sha = createHash('sha256').update(bytes).digest('hex');
    writeFileSync(join(dir, 'blobs', `${sha}.txt`), bytes);
    assert.throws(() => kb.rawBySha(sha), /No stored original/);
    const added = await kb.addRawFile(
      { sha256: sha, blob: `${sha}.txt`, size: bytes.length, title: 'stats-book.txt', path: 'courses/STA/stats-book.txt', kind: 'txt', text: bytes.toString() },
      'operator',
    );
    assert.equal(added.duplicate, false);
    assert.equal(kb.rawBySha(sha).id, added.id);
    assert.equal((await kb.addRawFile({ sha256: sha, blob: `${sha}.txt`, size: bytes.length, title: 'copy.txt', kind: 'txt', text: '' }, 'operator')).duplicate, true);
    assert.equal(kb.getRaw(added.id, new URLSearchParams()).meta.path, 'courses/STA/stats-book.txt');
    const other = createHash('sha256').update('x').digest('hex');
    writeFileSync(join(dir, 'blobs', `${other}.txt`), 'not x');
    await assert.rejects(kb.addRawFile({ sha256: other, blob: `${other}.txt`, size: 5, title: 't', kind: 'txt', text: '' }, 'operator'), /does not match/);
    await assert.rejects(kb.addRawFile({ sha256: other, blob: '../k.db', size: 5, title: 't', kind: 'txt', text: '' }, 'operator'), /blob must be/);
    await assert.rejects(kb.addRawFile({ sha256: other, blob: `${other}.pdf`, size: 5, title: 't', kind: 'pdf', text: '' }, 'operator'), /not in the blob folder/);
  });

  it('purges a fact with its older versions and scrubs the change log', () => {
    const { kb } = setup();
    kb.savePage({ title: 'Gym', type: 'habit' }, 'hermes');
    const v1 = kb.addFact({ page: 'Gym', text: 'workout at a secret place' }, 'hermes');
    const v2 = kb.changeFact(v1.id, { text: 'workout at another secret place' }, 'hermes');
    const result = kb.purge({ target: 'fact', id: v2.id, reason: 'saved by mistake' }, 'hermes');
    assert.equal(result.versions, 2);
    assert.equal(kb.getPage('Gym').facts.length, 0);
    const log = JSON.stringify(kb.changes(50));
    assert.ok(!log.includes('secret place'), 'the purged text is gone from the change log');
    assert.ok(kb.changes(5).some((c) => c.action === 'purge' && (c.detail as { reason: string }).reason === 'saved by mistake'));
  });

  it('purges pages, activities and originals (with the stored file)', async () => {
    const docs = mkdtempSync(join(tmpdir(), 'kb-docs-'));
    writeFileSync(join(docs, 'doc_0123456789ab_private.txt'), 'private notes');
    const { kb, dir } = setup({ documentsDir: docs });
    kb.savePage({ title: 'Old project', type: 'project' }, 'hermes');
    kb.addFact({ page: 'Old project', text: 'done in 2024' }, 'hermes');
    const act = kb.addActivity({ title: 'old project meeting', pages: ['Old project'] }, 'hermes');
    assert.equal(kb.purge({ target: 'page', page: 'Old project', reason: 'not needed' }, 'hermes').facts, 1);
    assert.equal(kb.findPage('Old project'), undefined);
    assert.deepEqual(kb.timeline(new URLSearchParams()).activities[0].pages, []);
    kb.purge({ target: 'activity', id: act.activity.id, reason: 'not needed' }, 'hermes');
    assert.equal(kb.timeline(new URLSearchParams()).activities.length, 0);
    assert.throws(() => kb.purge({ target: 'page', page: 'me', reason: 'x' }, 'hermes'), /owner page/);

    const doc = await kb.addDocument({ file: 'doc_0123456789ab_private.txt', text: 'private notes' }, 'hermes');
    kb.savePage({ title: 'Memo', type: 'other' }, 'hermes');
    const fact = kb.addFact({ page: 'Memo', text: 'there is a memo', sourceRawId: doc.id }, 'hermes');
    const blobs = join(dir, 'blobs');
    assert.equal(existsSync(join(blobs, `${createHash('sha256').update('private notes').digest('hex')}.txt`)), true);
    const purged = kb.purge({ target: 'raw', id: doc.id, reason: 'personal data' }, 'hermes');
    assert.equal(purged.fileDeleted, true);
    assert.throws(() => kb.getRaw(doc.id, new URLSearchParams()), /No raw item/);
    assert.equal(kb.getPage('Memo').facts[0].id, fact.id, 'facts that cited it stay, without the source');
    assert.equal((await kb.search('private', { kinds: ['raw'] })).length, 0);
    assert.throws(() => kb.purge({ target: 'raw', id: doc.id, reason: 'x' }, 'hermes'), /No raw item/);
    assert.throws(() => kb.purge({ target: 'fact', id: 'x' }, 'hermes'), /reason is required/);
  });

  it('keeps originals immutable outside a purge', () => {
    const { kb, db } = setup();
    const r = kb.addRaw({ source: 'note', kind: 'owner-note', text: 'keep me' }, 'hermes');
    assert.throws(() => db.prepare('DELETE FROM raw_items WHERE id = ?').run(r.id), /immutable/);
  });
});

describe('API', () => {
  const key = 'k'.repeat(40);
  let base = '';
  let close = () => {};
  before(async () => {
    const { kb } = setup();
    const server = createApi(kb, [{ name: 'hermes-broker', key }], { info() {}, warn() {} });
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    close = () => server.close();
  });
  after(() => close());
  const call = (path: string, init: RequestInit = {}, k: string | null = key) =>
    fetch(base + path, { ...init, headers: { ...(k ? { 'X-Knowledge-Key': k } : {}), 'Content-Type': 'application/json' } });

  it('requires the key and answers the listed routes', async () => {
    assert.equal((await call('/health', {}, null)).status, 200);
    assert.equal((await call('/status', {}, null)).status, 401);
    assert.equal((await call('/status', {}, 'wrong'.repeat(10))).status, 401);
    assert.equal((await call('/nope')).status, 404);
    assert.equal((await call('/pages', { method: 'PUT' })).status, 405);
    const saved = await call('/pages', { method: 'POST', body: JSON.stringify({ title: 'CSC303', type: 'course' }) });
    assert.equal(saved.status, 200);
    const fact = await call('/facts', { method: 'POST', body: JSON.stringify({ page: 'CSC303', text: 'Test 1: 10/15' }) });
    assert.equal(fact.status, 200);
    const page = (await (await call('/page?ref=csc303')).json()) as { facts: Array<{ text: string }> };
    assert.equal(page.facts[0].text, 'Test 1: 10/15');
    const missing = (await (await call('/page?ref=CSC30')).json()) as { code: string; similar: string[] };
    assert.equal(missing.code, 'not_found');
    assert.deepEqual(missing.similar, ['CSC303']);
    const search = (await (await call('/search?q=test&kinds=fact')).json()) as { results: unknown[] };
    assert.equal(search.results.length, 1);
    assert.equal((await call('/search?q=x&kinds=secret')).status, 400);
    assert.equal((await call('/raw', { method: 'POST', body: '[1]' })).status, 400);
    assert.equal((await call('/raw/file', { method: 'POST', body: '{}' })).status, 403, 'imports are operator-only');
    assert.equal((await call(`/raw/by-sha/${'a'.repeat(64)}`)).status, 403);
    const typed = await call('/facts', { method: 'POST', body: JSON.stringify({ page: 'CSC303', text: 'Test 2 12/15', kind: 'score' }) });
    assert.equal(((await typed.json()) as { kind: string }).kind, 'score');
    const badKind = await call('/facts', { method: 'POST', body: JSON.stringify({ page: 'CSC303', text: 'x', kind: 'grade' }) });
    assert.equal(badKind.status, 400);
    const listed = (await (await call('/facts?kind=score')).json()) as { facts: Array<{ text: string; kind: string }>; total: number };
    assert.deepEqual([listed.total, listed.facts[0].text], [1, 'Test 2 12/15']);
    assert.equal((await call('/facts?kind=grade')).status, 400);
    const change = (await (await call('/changes')).json()) as { changes: Array<{ actor: string }> };
    assert.equal(change.changes[0].actor, 'hermes');
  });
});
