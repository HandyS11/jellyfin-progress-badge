'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { badgeFor, nativeAgrees, decide } = require('../progress-badge.js');

const NOW = 10_000_000;
const count = (text) => ({ kind: 'count', text });
const DONE = { kind: 'done', text: '' };
const entry = (total, unplayed, ageMs, askedFor) => ({ total, unplayed, at: NOW - ageMs, askedFor });

test('decide: nothing cached yet -> native, fetch', () =>
  assert.deepEqual(decide(undefined, count('8'), NOW), { badge: null, fetch: true, wakeAt: null }));
test('decide: agrees, fresh -> badge, no refresh', () =>
  assert.deepEqual(decide(entry(8, 8, 1000, 'count:8'), count('8'), NOW),
    { badge: { kind: 'count', text: '0/8' }, fetch: false, wakeAt: null }));
test('decide: agrees but older than 5 min -> keep badge, background refresh (total-only changes)', () =>
  assert.deepEqual(decide(entry(3, 2, 301_000, 'count:2'), count('2'), NOW),
    { badge: { kind: 'count', text: '1/3' }, fetch: true, wakeAt: null }));
test('decide: "99+" hides changes -> refresh after 60 s', () => {
  assert.equal(decide(entry(204, 202, 59_000, 'count:99+'), count('99+'), NOW).fetch, false);
  assert.equal(decide(entry(204, 202, 61_000, 'count:99+'), count('99+'), NOW).fetch, true);
});
test('decide: server disagrees with the very number we asked about (group count) -> native, no refetch', () =>
  assert.deepEqual(decide(entry(17, 17, 10_000, 'count:3'), count('3'), NOW), { badge: null, fetch: false, wakeAt: null }));
test('decide: native changed within 5 s of the lookup -> native now, re-check when the window ends', () =>
  assert.deepEqual(decide(entry(8, 8, 1000, 'count:8'), DONE, NOW), { badge: null, fetch: false, wakeAt: NOW + 4000 }));
test('decide: native changed and data older than 5 s -> refetch', () =>
  assert.deepEqual(decide(entry(8, 8, 6000, 'count:8'), count('7'), NOW), { badge: null, fetch: true, wakeAt: null }));
test('decide: mark then undo within the window -> badge back once native agrees again', () =>
  assert.deepEqual(decide(entry(8, 8, 3000, 'count:8'), count('8'), NOW),
    { badge: { kind: 'count', text: '0/8' }, fetch: false, wakeAt: null }));

test('partly watched', () => assert.deepEqual(badgeFor(24, 17), { kind: 'count', text: '7/24' }));
test('nothing watched', () => assert.deepEqual(badgeFor(35, 35), { kind: 'count', text: '0/35' }));
test('no 99+ cap', () => assert.deepEqual(badgeFor(204, 54), { kind: 'count', text: '150/204' }));
test('all watched', () => assert.deepEqual(badgeFor(24, 0), { kind: 'done', text: '24' }));
test('invalid input', () => {
  for (const [t, u] of [[0, 0], [undefined, 3], [10, 11], [10, -1], [NaN, 1], [10, undefined]])
    assert.equal(badgeFor(t, u), null, `badgeFor(${t}, ${u})`);
});
test('native agrees', () => {
  assert.equal(nativeAgrees({ kind: 'count', text: '17' }, 17), true);
  assert.equal(nativeAgrees({ kind: 'count', text: '99+' }, 150), true);
  assert.equal(nativeAgrees({ kind: 'count', text: '150' }, 150), true);
  assert.equal(nativeAgrees({ kind: 'done', text: '' }, 0), true);
});
test('native disagrees (group count, stale cache)', () => {
  assert.equal(nativeAgrees({ kind: 'count', text: '3' }, 17), false);
  assert.equal(nativeAgrees({ kind: 'count', text: '99+' }, 50), false);
  assert.equal(nativeAgrees({ kind: 'done', text: '' }, 2), false);
  assert.equal(nativeAgrees({ kind: 'count', text: '5' }, 0), false);
});
