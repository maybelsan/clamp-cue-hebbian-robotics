export type Mode = 'responses' | 'client';
export type Phase = 'idle' | 'connecting' | 'live' | 'closing' | 'closed' | 'incomplete' | 'error';
export type ActivityStatus = 'running' | 'completed' | 'failed';

export interface ConsoleConfig {
  csrf: string;
  configured: boolean;
  deskMode?: boolean;
  model: string;
  backendModel: string;
  maxSessionSeconds: number;
  warp?: boolean; // server forwards optional dcid as transport.dcid
  nudgePath?: 'sideband' | 'datachannel';
  instantConnect?: boolean; // POST /api/connections + /api/connections/attach
}

export type ConsoleEvent =
  | { type: 'ready'; mode: Mode; startedAt: number; maxSessionSeconds: number }
  | {
      type: 'transcript';
      id: string;
      role: 'user' | 'assistant';
      text: string;
      startMs: number;
      endMs: number;
    }
  | { type: 'delegation'; id: string; status: ActivityStatus; mode: Mode; detail: string }
  | {
      type: 'tool';
      id: string;
      delegationId: string;
      name: string;
      arguments: unknown;
      result: unknown;
      status: ActivityStatus;
    }
  | { type: 'backend_text'; id: string; text: string }
  | { type: 'usage'; seconds: number; inputTokens: number; outputTokens: number }
  | { type: 'closing'; reason: string }
  | {
      type: 'closed';
      finalized: boolean;
      reason: string;
      seconds: number | null;
      inputTokens: number;
      outputTokens: number;
    }
  | { type: 'error'; code: string; message: string; action: string };

export interface TranscriptGroup {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  startMs: number;
  endMs: number;
}
