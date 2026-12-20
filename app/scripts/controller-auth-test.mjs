// Child of robot/check_auth.py. Only the parent's stub server is permitted.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { WebSocket } from 'ws';
if (
  process.env.CLAMP_TEST_HOME !== process.env.HOME ||
  !process.env.CLAMP_TEST_HOME ||
  Number(process.env.ROBOT_PORT) < 1024 ||
  !process.env.ROBOT_PORT ||
  process.env.ROBOT_URL !== 'http://127.0.0.1:' + process.env.ROBOT_PORT
)
  throw Error('Run check_auth.py');
const robot = await import('../server/robotClient.ts');
const { operatorHeader } = await import('../server/controllerAuth.ts');
const { createHttpApp } = await import('../server/http.ts');
const origin = 'http://127.0.0.1:3000';
const app = createHttpApp({ origin }, {});
app.server.listen(0, '127.0.0.1');
await once(app.server, 'listening');
const url = 'http://127.0.0.1:' + app.server.address().port;
const headers = { Authorization: operatorHeader() };
try {
  assert.equal((await robot.task('test only')).ok, true);
  assert.equal((await robot.stop()).ok, true);
  assert.equal((await robot.cameraJpeg()).bytes.toString(), 'fixture');
  const http = await import('node:http');
  const get = (extra) =>
    new Promise((resolve, reject) => {
      http
        .get(url + '/api/armcam.jpg', { headers: { Host: '127.0.0.1:3000', ...extra } }, (r) => {
          r.resume();
          resolve(r.statusCode);
        })
        .on('error', reject);
    });
  assert.equal(await get({}), 401);
  assert.equal(await get(headers), 200);
  assert.equal(await get({ ...headers, Origin: 'https://other.invalid' }), 403);
  for (const authorized of [false, true]) {
    const ws = new WebSocket(url.replace('http:', 'ws:') + '/api/buddy', {
      origin,
      headers: { Host: '127.0.0.1:3000', ...(authorized ? headers : {}) },
    });
    const status = await new Promise((resolve, reject) => {
      ws.once('unexpected-response', (_req, res) => {
        res.resume();
        resolve(res.statusCode);
      });
      ws.once('open', () => {
        resolve(101);
        ws.close();
      });
      ws.once('error', reject);
    });
    assert.equal(status, authorized ? 101 : 403);
  }
} finally {
  await app.dispose();
  app.server.close();
}
console.log('Node robot client, HTTP gateway and WebSocket checks passed');
