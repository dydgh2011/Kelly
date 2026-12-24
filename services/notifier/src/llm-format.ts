import { ValidationError } from './format.js';

/** Events from the LLM gateway (free quota switch, paid approval needed, paid daily cap, main model not answering). */
export type LlmEvent =
  | { kind: 'free_switch'; pool: string; label: string; used: number; limit: number; unit: 'tokens' | 'requests' }
  | { kind: 'paid_needed'; alias: string; capUsd: number }
  | { kind: 'paid_cap'; spentUsd: number; capUsd: number }
  | { kind: 'main_down'; reason: 'limit' | 'login' | 'error' };

const MAIN_DOWN = {
  limit: 'The ChatGPT plan limit is reached. It opens again by itself.',
  login: 'The Codex login does not work any more. Please sign in again.',
  error: 'It did not answer. I will try it again in a few minutes.',
};

function obj(value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new ValidationError(`${field} must be an object`);
  return value as Record<string, unknown>;
}

function only(o: Record<string, unknown>, allowed: string[]): void {
  const extra = Object.keys(o).filter((k) => !allowed.includes(k));
  if (extra.length) throw new ValidationError(`llm: unexpected fields ${extra.join(', ')}`);
}

function id(value: unknown, field: string): string {
  if (typeof value !== 'string' || !/^[a-z0-9][a-z0-9._-]{0,63}$/.test(value)) throw new ValidationError(`${field} must be a short id`);
  return value;
}

function label(value: unknown): string {
  if (typeof value !== 'string' || value.length > 60 || /[`<>@\n]/.test(value)) throw new ValidationError('label must be plain text up to 60 characters');
  return value;
}

function amount(value: unknown, field: string, max: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > max) throw new ValidationError(`${field} must be a number 0-${max}`);
  return value;
}

export function parseLlm(value: unknown): LlmEvent {
  const o = obj(value, 'llm');
  if (o.kind === 'free_switch') {
    only(o, ['kind', 'pool', 'label', 'used', 'limit', 'unit']);
    if (o.unit !== 'tokens' && o.unit !== 'requests') throw new ValidationError('unit must be tokens or requests');
    return { kind: 'free_switch', pool: id(o.pool, 'pool'), label: label(o.label), used: amount(o.used, 'used', 1e12), limit: amount(o.limit, 'limit', 1e12), unit: o.unit };
  }
  if (o.kind === 'paid_needed') {
    only(o, ['kind', 'alias', 'capUsd']);
    return { kind: 'paid_needed', alias: id(o.alias, 'alias'), capUsd: amount(o.capUsd, 'capUsd', 100) };
  }
  if (o.kind === 'paid_cap') {
    only(o, ['kind', 'spentUsd', 'capUsd']);
    return { kind: 'paid_cap', spentUsd: amount(o.spentUsd, 'spentUsd', 1000), capUsd: amount(o.capUsd, 'capUsd', 100) };
  }
  if (o.kind === 'main_down') {
    only(o, ['kind', 'reason']);
    if (o.reason !== 'limit' && o.reason !== 'login' && o.reason !== 'error') throw new ValidationError('reason must be limit, login or error');
    return { kind: 'main_down', reason: o.reason };
  }
  throw new ValidationError('llm.kind must be free_switch, paid_needed, paid_cap or main_down');
}

function short(n: number, unit: 'tokens' | 'requests'): string {
  if (unit === 'requests') return `${Math.round(n)} requests`;
  return n >= 1_000_000 ? `${(n / 1_000_000).toFixed(2)}M` : `${Math.round(n / 1000)}K`;
}

export function formatLlm(e: LlmEvent, mentionUserId: string | null): string {
  const mention = mentionUserId ? `<@${mentionUserId}> ` : '';
  if (e.kind === 'free_switch') {
    return `**🤖 ${e.label} is close to today's limit** (${short(e.used, e.unit)} / ${short(e.limit, e.unit)})\nMoving to the next free route. It never moves to a paid one.`;
  }
  if (e.kind === 'main_down') {
    return `${e.reason === 'login' ? mention : ''}**🤖 Kelly's main model (Codex) is not available**\n${MAIN_DOWN[e.reason]}\nUntil then a free or local model answers. It never moves to a paid one by itself.`;
  }
  if (e.kind === 'paid_needed') {
    return `${mention}**🤖 Today's free AI quota is used up**\nKelly needs the paid route (OpenAI Private nano) to answer: at most $${e.capUsd.toFixed(2)} a day, only until midnight.\nTo allow it: \`/ai-paid on\` in Discord. Otherwise Kelly rests until the free quota opens again.`;
  }
  return `${mention}**🤖 Today's paid AI cap is reached** ($${e.spentUsd.toFixed(2)} / $${e.capUsd.toFixed(2)})\nKelly rests until the free quota opens again tomorrow.`;
}
