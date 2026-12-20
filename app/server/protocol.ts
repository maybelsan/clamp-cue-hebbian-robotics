import { randomUUID } from 'node:crypto';
import type { Mode } from '../shared/types.ts';
import { backendInstructions, frontendInstructions } from './director.ts';
import { toolDefinitions } from './tools.ts';

export type WireEvent = Record<string, unknown> & { type: string };
export interface FunctionOutput {
  type: 'function_call_output';
  call_id: string;
  output: string;
}
export const MODEL = 'gpt-live-1.2';
export const MAX_TOOL_BATCH_BYTES = 30 * 1024;
export const MAX_TOOL_BATCH_ITEMS = 128;
export function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
export function event(type: string, fields: Record<string, unknown> = {}): WireEvent {
  return { type, event_id: `event_${randomUUID()}`, ...fields };
}
export function sessionConfiguration(mode: Mode, backendModel: string) {
  return {
    model: MODEL,
    instructions: frontendInstructions(),
    speech_eagerness: process.env.BUDDY_SPEECH_EAGERNESS || 'high',
    audio: { output: { voice: process.env.BUDDY_VOICE || 'marin' } },
    delegation:
      mode === 'responses'
        ? {
            type: 'responses',
            responses: {
              model: backendModel,
              instructions: backendInstructions(),
              tools: toolDefinitions,
              tool_choice: 'auto',
              parallel_tool_calls: false,
              max_output_tokens: Number(process.env.BUDDY_BACKEND_MAX_TOKENS) || 256,
              // Latency: default reasoning on terra was 5-7 s/call (docs/RESEARCH.md); none ~1.9-2.4 s.
              ...(process.env.BUDDY_BACKEND_EFFORT !== ''
                ? { reasoning: { effort: process.env.BUDDY_BACKEND_EFFORT || 'none' } }
                : {}),
              ...(process.env.BUDDY_SERVICE_TIER !== ''
                ? { service_tier: process.env.BUDDY_SERVICE_TIER || 'priority' }
                : {}),
            },
          }
        : { type: 'client' },
    client: {
      data_channel: {
        allowed_client_events:
          process.env.BUDDY_DC_APPENDS === '0'
            ? ['session.close']
            : ['session.close', 'session.thinking.append', 'session.instructions.append'],
        allowed_server_events: [{ type: 'session.started' }, { type: 'session.closed' }, { type: 'error' }],
      },
    },
  };
}

// Bound the whole shared buffer, including JSON escaping, rather than treating
// the 32 KiB limit as a per-tool allowance.
export function boundFunctionOutputs(outputs: FunctionOutput[]): FunctionOutput[] {
  if (outputs.length > MAX_TOOL_BATCH_ITEMS) throw new Error('Too many tool outputs.');
  const bytes = (items: FunctionOutput[]) => Buffer.byteLength(JSON.stringify(items));
  if (bytes(outputs) <= MAX_TOOL_BATCH_BYTES) return outputs;
  let remaining = MAX_TOOL_BATCH_BYTES - 2 - Math.max(0, outputs.length - 1);
  const bounded = outputs.map((item, index) => {
    const budget = Math.floor(remaining / (outputs.length - index));
    let candidate = { ...item };
    if (Buffer.byteLength(JSON.stringify(candidate)) > budget) {
      const suffix = '\n[Result truncated to fit the tool-result buffer.]';
      candidate.output = suffix;
      if (Buffer.byteLength(JSON.stringify(candidate)) > budget)
        throw new Error('Tool metadata exceeds the shared buffer.');
      const chars = Array.from(item.output);
      let low = 0,
        high = chars.length;
      while (low < high) {
        const mid = Math.ceil((low + high) / 2);
        if (
          Buffer.byteLength(JSON.stringify({ ...item, output: chars.slice(0, mid).join('') + suffix })) <=
          budget
        )
          low = mid;
        else high = mid - 1;
      }
      candidate = { ...item, output: chars.slice(0, low).join('') + suffix };
    }
    remaining -= Buffer.byteLength(JSON.stringify(candidate));
    return candidate;
  });
  if (bytes(bounded) > MAX_TOOL_BATCH_BYTES) throw new Error('Tool batch exceeds the shared buffer.');
  return bounded;
}

// 400 UTF-8 bytes is a conservative bound for the 500-token append limit.
export function commentaryAppends(delegationId: string, text: string): WireEvent[] {
  if (!delegationId) throw new Error('A client delegation ID is required.');
  const chunks: string[] = [];
  let chunk = '';
  for (const char of text) {
    if (Buffer.byteLength(chunk + char) > 400) {
      chunks.push(chunk);
      chunk = '';
    }
    chunk += char;
  }
  if (chunk) chunks.push(chunk);
  return chunks.map((content) =>
    event('session.commentary.append', { delegation_id: delegationId, content }),
  );
}

export class TranscriptLedger {
  private fragments: { id: string; role: string; text: string; startMs: number }[] = [];
  private seen = new Set<string>();
  add(id: string, role: string, text: string, startMs: number) {
    if (!text || this.seen.has(id)) return false;
    this.seen.add(id);
    this.fragments.push({ id, role, text, startMs });
    while (this.fragments.length > 256 || this.fragments.reduce((n, f) => n + f.text.length, 0) > 12000) {
      const removed = this.fragments.shift();
      if (removed) this.seen.delete(removed.id);
    }
    return true;
  }
  context() {
    return [...this.fragments]
      .sort((a, b) => a.startMs - b.startMs)
      .map((f) => `[${(f.startMs / 1000).toFixed(1)}s] ${f.role}: ${f.text}`)
      .join('\n');
  }
}
