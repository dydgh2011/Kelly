import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { ValidationError } from './format.js';
import { formatSchool, parseSchool } from './school-format.js';

describe('school events', () => {
  it('renders important items with a mention and digests without', () => {
    const now = formatSchool(parseSchool({
      mode: 'now',
      items: [{ service: 'quercus', kind: 'grade', course: 'CSC301', title: 'Graded: A2 - 18/20', summary: 'A2 marks are out', url: 'https://q.utoronto.ca/courses/1/assignments/2' }],
    }), '42424242');
    assert.match(now, /^<@42424242> \*\*📌 New from school\*\*/);
    assert.match(now, /📊 Quercus \[CSC301\] Graded: A2 - 18\/20/);
    assert.match(now, /<https:\/\/q\.utoronto\.ca\/courses\/1\/assignments\/2>/);
    const digest = formatSchool(parseSchool({ mode: 'digest', items: [{ service: 'piazza', kind: 'post', course: 'STA 301', title: '@12 question', summary: null, url: null }], more: 3 }), '42424242');
    assert.doesNotMatch(digest, /<@/);
    assert.match(digest, /and 3 more/);
  });

  it('sends ordinary mail right away without a ping', () => {
    const out = formatSchool(parseSchool({
      mode: 'now', ping: false,
      items: [{ service: 'gmail', kind: 'email', course: null, title: 'Club: newsletter', summary: 'Club news', url: null }],
    }), '42424242');
    assert.match(out, /^\*\*📬 New mail\*\*/);
    assert.doesNotMatch(out, /<@/);
    assert.throws(() => parseSchool({ mode: 'now', ping: 'yes', items: [{ service: 'outlook', kind: 'email', course: null, title: 't', summary: null, url: null }] }), ValidationError);
  });

  it('keeps text from school services plain: no mentions, links or markdown', () => {
    const out = formatSchool(parseSchool({
      mode: 'digest',
      items: [{ service: 'outlook', kind: 'email', course: null, title: '@everyone **click** [here](https://evil.example)', summary: '`code` <@1>', url: 'https://evil.example/x' }],
    }), null);
    assert.doesNotMatch(out, /@everyone/);
    assert.doesNotMatch(out, /\]\(https/);
    assert.doesNotMatch(out, /evil\.example\/x/); // only school hosts become links
    assert.doesNotMatch(out, /`/);
  });

  it('rejects unknown fields and services', () => {
    assert.throws(() => parseSchool({ mode: 'now', items: [{ service: 'acorn', kind: 'grade', course: null, title: 'x', summary: null, url: null }] }), ValidationError);
    assert.throws(() => parseSchool({ mode: 'now', items: [], extra: 1 }), ValidationError);
    assert.throws(() => parseSchool({ mode: 'later', items: [{ service: 'piazza', kind: 'post', course: null, title: 'x', summary: null, url: null }] }), ValidationError);
  });
});
