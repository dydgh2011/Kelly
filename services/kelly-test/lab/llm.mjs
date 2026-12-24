// The only way out of the practice stack: Kelly's model calls, forwarded to the real llm-gateway.
// - records which model answered and the tokens (POST /lab/mark names the test, GET /lab/usage)
// - stops at KT_TOKENS_PER_DAY practice tokens (UTC day), before the owner's free quota is used up
// - route "codex" (set with the mark) goes to the owner's Codex login instead, counted apart from the free quota
// - never lets an answer of another model count: the caller sees `models` and discards the run
// - kelly-aux (titles, background review) is answered here: it is not under test and shares Groq's limit with school
import { appendFileSync, existsSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';

const GATEWAY = 'http://llm-gateway:8094', KEY = process.env.LLM_GATEWAY_KEY, CODEX = 'http://codex:8095', LIMITS = { gateway: Number(process.env.KT_TOKENS_PER_DAY), codex: Number(process.env.KT_CODEX_TOKENS_PER_DAY) }, LOG = '/usage/usage.jsonl';
const utcDay = () => new Date().toISOString().slice(0, 10);
const used = (d, route) => (existsSync(LOG) ? readFileSync(LOG, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)).filter((r) => r.day === d && (r.route ?? 'gateway') === route).reduce((n, r) => n + r.tokens, 0) : 0);
let mark = '', rows = [], route = 'gateway', codexModel = '';

createServer(async (req, res) => {
  let text = '';
  for await (const c of req) text += c;
  const send = (s, b) => { res.writeHead(s, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(b)); };
  if (req.url === '/health') return send(200, { status: 'ok' });
  if (req.url === '/lab/mark') { const m = JSON.parse(text); mark = m.mark; codexModel = m.codex ?? ''; route = codexModel ? 'codex' : 'gateway'; rows = []; return send(200, { usedToday: used(utcDay(), route), limit: LIMITS[route] }); }
  if (req.url === '/lab/usage') return send(200, { rows, usedToday: used(utcDay(), route), limit: LIMITS[route] });
  if (req.url === '/lab/codex-models') { try { const r = await fetch(`${CODEX}/models`); return send(r.status, await r.json()); } catch (error) { return send(502, { error: { message: error.message } }); } }
  if (req.method === 'GET' && /\/models$/.test(req.url)) return send(200, { object: 'list', data: [{ id: 'kelly', object: 'model' }, { id: 'kelly-aux', object: 'model' }] });
  if (req.method !== 'POST' || !/\/chat\/completions$/.test(req.url)) return send(404, { error: { message: 'not available in the practice stack' } });
  const body = JSON.parse(text);
  if (body.model !== 'kelly') {
    const msg = { role: 'assistant', content: 'ok' }, base = { id: 'lab', created: 0, model: 'lab-stub' };
    if (!body.stream) return send(200, { ...base, object: 'chat.completion', choices: [{ index: 0, message: msg, finish_reason: 'stop' }], usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 } });
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.write(`data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: msg, finish_reason: 'stop' }] })}\n\n`);
    return res.end('data: [DONE]\n\n');
  }
  if (used(utcDay(), route) >= LIMITS[route]) return send(403, { error: { message: 'practice token limit for today reached', type: 'lab_limit' } });
  const t0 = Date.now();
  try {
    if (body.stream) body.stream_options = { ...body.stream_options, include_usage: true };
    if (codexModel) body.model = codexModel;
    const up = await fetch(`${codexModel ? CODEX : GATEWAY}/v1/chat/completions`, { method: 'POST', headers: { 'Content-Type': 'application/json', ...(codexModel ? {} : { Authorization: `Bearer ${KEY}` }) }, body: JSON.stringify(body) });
    res.writeHead(up.status, { 'Content-Type': up.headers.get('content-type') ?? 'application/json' });
    let all = '';
    const dec = new TextDecoder();
    for await (const chunk of up.body) { res.write(chunk); all += dec.decode(chunk, { stream: true }); }
    res.end();
    const parts = body.stream ? all.split('\n').filter((l) => l.startsWith('data: {')).map((l) => JSON.parse(l.slice(6))) : [JSON.parse(all)];
    const usage = parts.findLast((x) => x.usage)?.usage ?? {}, model = parts.find((x) => x.model)?.model ?? '?';
    const row = { day: utcDay(), at: new Date().toISOString(), mark, route, model, status: up.status, tokens: usage.total_tokens ?? 0, prompt: usage.prompt_tokens ?? 0, cached: usage.prompt_tokens_details?.cached_tokens ?? 0, completion: usage.completion_tokens ?? 0, ms: Date.now() - t0 };
    if (up.status !== 200) row.error = all.slice(0, 300);
    rows.push(row);
    appendFileSync(LOG, JSON.stringify(row) + '\n');
  } catch (error) {
    rows.push({ mark, model: '?', status: 0, tokens: 0, error: String(error) });
    if (!res.headersSent) send(502, { error: { message: `lab: ${error.message}` } }); else res.end();
  }
}).listen(8094, () => console.log(`llm forwarder, ${JSON.stringify(LIMITS)} tokens a day`));
