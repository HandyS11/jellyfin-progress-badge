'use strict';
// Runs the browser part of progress-badge.js in a vm with a minimal fake DOM, a controllable
// clock and a fake Jellyfin server, to check the scan → fetch → badge cycle end to end.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SCRIPT = process.env.PB_SCRIPT || path.join(__dirname, '..', 'progress-badge.js');
const SOURCE = fs.readFileSync(SCRIPT, 'utf8');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function indicator(id, type, cls, text) {
  const card = { attrs: { 'data-id': id, 'data-type': type }, getAttribute(k) { return this.attrs[k]; } };
  const style = {};
  const el = {
    classes: new Set(cls), textContent: text, dataset: {},
    classList: { contains: (c) => el.classes.has(c) },
    style: { getPropertyValue: (k) => style[k] || '', setProperty: (k, v) => { style[k] = v; } },
    closest: () => card,
  };
  return el;
}

/** Boots the script against `server` ({ id: { total, unplayed } }). Returns the fake page. */
async function boot(server, { fail = false, user = 'u1' } = {}) {
  const page = { els: [], requests: [], now: 1e12, user, fail };
  const ctx = {
    console: { debug() {} }, setTimeout, clearTimeout, Promise, Set, Map, Array, String, Number, Object, Error, Math,
    Date: { now: () => page.now },
    getComputedStyle: () => ({ fontSize: '14px' }),
    MutationObserver: class { observe() {} },
    document: {
      body: {}, head: { appendChild() {} }, getElementById: () => null, createElement: () => ({}),
      querySelectorAll: (sel) => (sel === '[data-pb]' ? page.els.filter((e) => e.dataset.pb !== undefined) : page.els),
    },
  };
  ctx.window = ctx;
  ctx.ApiClient = {
    getCurrentUserId: () => page.user,
    getUrl: (_path, query) => query,
    getJSON: async (query) => {
      page.requests.push(query.ids.split(','));
      if (page.fail) throw new Error('server down');
      return { Items: query.ids.split(',').filter((id) => server[id]).map((id) => ({
        Id: id, RecursiveItemCount: server[id].total, UserData: { UnplayedItemCount: server[id].unplayed },
      })) };
    },
  };
  vm.createContext(ctx);
  // Running the script under test is the point of this harness (sandboxed context, local file).
  vm.runInContext(SOURCE, ctx, { filename: SCRIPT }); // eslint-disable-line sonarjs/code-eval
  page.api = ctx.__progressBadge;
  page.show = (...els) => { page.els.length = 0; page.els.push(...els); };
  page.settle = async () => { page.api.scanNow(); await sleep(350); };
  await sleep(20);
  return page;
}

test('runtime: badges a card from one lookup', async () => {
  const page = await boot({ S: { total: 24, unplayed: 17 } });
  const card = indicator('S', 'Series', ['countIndicator'], '17');
  page.show(card);
  await page.settle();
  assert.equal(card.dataset.pb, '7/24');
  assert.equal(page.requests.length, 1);
});

test('runtime: fully watched keeps the tick and adds the total', async () => {
  const page = await boot({ S: { total: 18, unplayed: 0 } });
  const card = indicator('S', 'Series', ['playedIndicator'], '');
  page.show(card);
  await page.settle();
  assert.equal(card.dataset.pb, '18');
});

test('runtime: zero-total season and unhandled card types stay native', async () => {
  const page = await boot({ Z: { total: 0, unplayed: 0 }, M: { total: 1, unplayed: 1 } });
  const season = indicator('Z', 'Season', ['playedIndicator'], '');
  const movie = indicator('M', 'Movie', ['countIndicator'], '1');
  page.show(season, movie);
  await page.settle();
  assert.equal(season.dataset.pb, undefined);
  assert.equal(movie.dataset.pb, undefined);
  assert.deepEqual(page.requests, [['Z']]);
});

test('runtime: a group count ("3 new") stays native after a single lookup', async () => {
  const page = await boot({ S: { total: 17, unplayed: 17 } });
  const card = indicator('S', 'Series', ['countIndicator'], '3');
  page.show(card);
  for (let i = 0; i < 4; i++) { await page.settle(); page.now += 60000; }
  assert.equal(card.dataset.pb, undefined);
  assert.equal(page.requests.length, 1);
});

test('runtime: mark watched then undo within 5 s recovers the badge', async () => {
  const server = { S: { total: 8, unplayed: 8 } };
  const page = await boot(server);
  page.show(indicator('S', 'Series', ['countIndicator'], '8'));
  await page.settle();
  page.now += 60000;
  server.S.unplayed = 0;
  page.show(indicator('S', 'Series', ['playedIndicator'], ''));
  await page.settle();
  page.now += 3000;
  server.S.unplayed = 8;
  const back = indicator('S', 'Series', ['countIndicator'], '8');
  page.show(back);
  await page.settle();
  page.now += 6000;
  await page.settle();
  assert.equal(back.dataset.pb, '0/8');
});

test('runtime: a "99+" card is refreshed after 60 s', async () => {
  const server = { B: { total: 204, unplayed: 202 } };
  const page = await boot(server);
  const card = indicator('B', 'Series', ['countIndicator'], '99+');
  page.show(card);
  await page.settle();
  assert.equal(card.dataset.pb, '2/204');
  server.B.unplayed = 199; // watched elsewhere; the native badge still says 99+
  page.now += 61000;
  await page.settle();
  await page.settle();
  assert.equal(card.dataset.pb, '5/204');
});

test('runtime: a total-only change shows up after the 5 min refresh', async () => {
  const server = { X: { total: 3, unplayed: 2 } };
  const page = await boot(server);
  const card = indicator('X', 'BoxSet', ['countIndicator'], '2');
  page.show(card);
  await page.settle();
  server.X.total = 4; // a watched movie joins the collection
  page.now += 301000;
  await page.settle();
  await page.settle();
  assert.equal(card.dataset.pb, '2/4');
});

test('runtime: lookups are batched by 100 ids', async () => {
  const server = {};
  const cards = [];
  for (let i = 0; i < 230; i++) {
    server['id' + i] = { total: 10, unplayed: 10 };
    cards.push(indicator('id' + i, 'Series', ['countIndicator'], '10'));
  }
  const page = await boot(server);
  page.show(...cards);
  await page.settle();
  assert.deepEqual(page.requests.map((r) => r.length), [100, 100, 30]);
  assert.ok(cards.every((c) => c.dataset.pb === '0/10'));
});

test('runtime: when the server fails, natives stay and the ids back off for 60 s', async () => {
  const page = await boot({ S: { total: 8, unplayed: 8 } }, { fail: true });
  const card = indicator('S', 'Series', ['countIndicator'], '8');
  page.show(card);
  await page.settle();
  await page.settle();
  page.now += 30000;
  await page.settle();
  assert.equal(card.dataset.pb, undefined);
  assert.equal(page.requests.length, 1);
  assert.equal(page.api.stats().failures, 1);
  page.fail = false;
  page.now += 31000;
  await page.settle();
  await page.settle();
  assert.equal(card.dataset.pb, '0/8');
});

test('runtime: switching user drops the previous user\'s data', async () => {
  const server = { S: { total: 8, unplayed: 8 } };
  const page = await boot(server);
  const card = indicator('S', 'Series', ['countIndicator'], '8');
  page.show(card);
  await page.settle();
  page.user = 'u2';
  server.S.unplayed = 2;
  const other = indicator('S', 'Series', ['countIndicator'], '2');
  page.show(other);
  await page.settle();
  await page.settle();
  assert.equal(other.dataset.pb, '6/8');
  assert.equal(page.requests.length, 2);
});

test('runtime: re-checks on its own when the 5 s window ends', async () => {
  const server = { S: { total: 8, unplayed: 8 } };
  const page = await boot(server);
  page.show(indicator('S', 'Series', ['countIndicator'], '8'));
  await page.settle();
  page.now += 4900; // native changes just before the window closes...
  server.S.unplayed = 7;
  const card = indicator('S', 'Series', ['countIndicator'], '7');
  page.show(card);
  page.api.scanNow();
  assert.equal(card.dataset.pb, undefined);
  page.now += 200; // ...and nothing else triggers a scan: only the wake timer can
  await sleep(600);
  assert.equal(card.dataset.pb, '1/8');
});
