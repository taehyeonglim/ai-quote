import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import test from 'node:test';
import {checkReleaseRecord} from '../scripts/check-editorial.mjs';

test('new or edited content cannot deploy without its own verification receipt', () => {
  const previous = {id: 'existing-entry', ko: '기존 번역'};
  const digest = createHash('sha256').update(JSON.stringify(previous)).digest('hex');
  const pending = {'existing-entry': {digest, reviewIssue: 1}};
  checkReleaseRecord(previous, null, pending);
  assert.throws(() => checkReleaseRecord({...previous, ko: '수정된 번역'}, null, pending));
  assert.throws(() => checkReleaseRecord({...previous, id: 'new-record'}, null, pending));
});
