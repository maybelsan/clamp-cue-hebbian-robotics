import { createHmac, timingSafeEqual } from 'node:crypto';
import { constants, closeSync, fstatSync, lstatSync, openSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

function credentials() {
  const root = join(homedir(), '.clamp-control');
  const uid = process.getuid?.();
  const dir = lstatSync(root);
  if (!dir.isDirectory() || dir.uid !== uid || dir.mode & 0o077)
    throw new Error('Private operator directory required');
  const fd = openSync(
    join(root, 'credentials.json'),
    constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
  );
  try {
    const st = fstatSync(fd);
    if (!st.isFile() || st.uid !== uid || st.mode & 0o077 || st.size > 512 || st.nlink !== 1)
      throw new Error('Private controller credentials required');
    const data = JSON.parse(readFileSync(fd, 'utf8'));
    if (
      typeof data.robot !== 'string' ||
      !/^[a-f0-9]{64}$/.test(data.robot) ||
      typeof data.operator !== 'string' ||
      !/^[a-f0-9]{32}$/.test(data.operator)
    )
      throw new Error('Invalid controller credentials');
    return data as { robot: string; operator: string };
  } finally {
    closeSync(fd);
  }
}

export const signDesk = (payload: string) =>
  createHmac('sha256', credentials().operator).update(payload).digest('hex');
export const robotHeader = () => 'Bearer ' + credentials().robot;
export const operatorHeader = () =>
  'Basic ' + Buffer.from('operator:' + credentials().operator).toString('base64');
export function isOperator(header?: string) {
  if (!header) return false;
  const actual = Buffer.from(header);
  const expected = Buffer.from(operatorHeader());
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}
