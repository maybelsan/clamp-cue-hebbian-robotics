import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createFocusHelper } from '../server/signals.ts';

test('Desk detection needs opt-in, sends only categories and stops cleanly', () => {
  let emit;
  let stops = 0;
  const helper = createFocusHelper(true, (listener) => {
    emit = listener;
    return () => {
      stops++;
    };
  });
  assert.equal(helper.status('demo').enabled, false);
  assert.equal(emit, undefined);
  helper.set('demo', true);
  emit({ type: 'front', app: 'Google Chrome', bundle: 'com.google.Chrome' });
  emit({ type: 'title', title: 'Example - YouTube' });
  assert.deepEqual(helper.status('demo'), { enabled: true, distracted: true, available: true });
  assert.equal(helper.status('other').distracted, false);
  emit({ type: 'title', title: 'Annual plan' });
  assert.equal(helper.status('demo').distracted, false);
  emit({ type: 'front', app: 'X', bundle: 'app' });
  assert.equal(helper.status('demo').distracted, true);
  helper.set('demo', false);
  emit({ type: 'front', app: 'Reddit', bundle: 'app' });
  assert.equal(helper.status('demo').distracted, false);
  assert.equal(stops, 1);
});
