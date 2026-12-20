import assert from 'node:assert/strict';
import { test } from 'node:test';

test('desk mode ignores inherited cloud memory credentials', async (t) => {
  process.env.GATEKEEP_DESK = '1';
  process.env.SUPABASE_URL = 'https://example.invalid';
  process.env.SUPABASE_KEY = 'test-only';
  const request = t.mock.method(globalThis, 'fetch', async () => new Response('[]'));
  const memory = await import('../server/memory.ts');
  assert.equal(memory.memoryEnabled, false);
  await memory.loadToday();
  memory.remember('phone', 'fixture');
  assert.equal(request.mock.callCount(), 0);
});
