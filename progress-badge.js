/* Jellyfin progress badge — shows watched/total (7/24, ✓ 24) on series, season and collection posters.
 * https://github.com/HandyS11/jellyfin-progress-badge (MIT)
 * Paste into Dashboard → JavaScript Injector as a custom script with "Requires authentication" on.
 */
(function () {
  'use strict';

  /** Badge for a card, or null when the data can't be trusted (native badge stays). */
  function badgeFor(total, unplayed) {
    if (!Number.isInteger(total) || total <= 0) return null;
    if (!Number.isInteger(unplayed) || unplayed < 0 || unplayed > total) return null;
    if (unplayed === 0) return { kind: 'done', text: String(total) };
    return { kind: 'count', text: (total - unplayed) + '/' + total };
  }

  /** Does the native indicator show this unplayed count? (raw number, or "99+" from the first render) */
  function nativeAgrees(native, unplayed) {
    if (native.kind === 'done') return unplayed === 0;
    const text = native.text.trim();
    return unplayed > 0 && (text === String(unplayed) || (unplayed >= 100 && text === '99+'));
  }

  /** Identifies what the native indicator shows, e.g. "count:17" or "done:". */
  function nativeKey(native) {
    return native.kind + ':' + native.text.trim();
  }

  const FRESH_MS = 5000;        // never look the same item up twice within this window
  const TTL_MS = 300000;        // cached data older than this is refreshed in the background
  const TTL_CAPPED_MS = 60000;  // ...sooner behind a "99+" badge, which can't reveal changes

  /**
   * What one card should show, given the cached entry for its item ({ total, unplayed, at,
   * askedFor: the native key the lookup was made for }) and the native indicator now on screen.
   * Returns { badge: badge|null (null = leave native), fetch: bool, wakeAt: time to re-check|null }.
   */
  function decide(entry, native, now) {
    if (!entry) return { badge: null, fetch: true, wakeAt: null };
    const age = now - entry.at;
    if (nativeAgrees(native, entry.unplayed)) {
      const ttl = native.text.trim() === '99+' ? TTL_CAPPED_MS : TTL_MS;
      return { badge: badgeFor(entry.total, entry.unplayed), fetch: age > ttl, wakeAt: null };
    }
    // The server answered for exactly this native number and disagrees: it counts something else.
    if (nativeKey(native) === entry.askedFor) return { badge: null, fetch: age > TTL_MS, wakeAt: null };
    // The native number changed since the lookup (e.g. marked watched): look again, rate-limited.
    if (age < FRESH_MS) return { badge: null, fetch: false, wakeAt: entry.at + FRESH_MS };
    return { badge: null, fetch: true, wakeAt: null };
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { badgeFor, nativeAgrees, decide };
  }
  if (typeof window === 'undefined' || window.__progressBadge) return;

  // ---- Runtime (browser only) -------------------------------------------------------------
  const TYPES = new Set(['Series', 'Season', 'BoxSet']);
  const BATCH = 100;        // ids per request
  const DEBOUNCE_MS = 150;  // scan + fetch debounce
  const RETRY_MS = 60000;   // failed ids wait this long before another request
  const CSS =
    '.countIndicator[data-pb]{font-size:0;width:auto;height:auto;border-radius:999px}' +
    '.countIndicator[data-pb]::after{content:attr(data-pb);font-size:var(--pb-fs,.75rem);height:2em;' +
    'min-width:2em;padding:0 .5em;box-sizing:border-box;display:flex;align-items:center;' +
    'justify-content:center;white-space:nowrap;font-weight:500}' +
    '.playedIndicator[data-pb]{width:auto;padding:0 .55em 0 .3em;border-radius:999px}' +
    // React cards draw the tick as an auto-sized SVG that fills the 2em circle; pin it to that size.
    '.playedIndicator[data-pb] svg.indicatorIcon{width:1.25em;height:1.25em;flex:none}' +
    '.playedIndicator[data-pb]::after{content:attr(data-pb);font-size:1.1em;margin-left:.1em;' +
    'white-space:nowrap;font-weight:500;flex:none}';

  const cache = new Map();    // itemId -> { total, unplayed, at, askedFor } (see decide)
  const failedAt = new Map(); // itemId -> time of the failed/empty lookup
  const queue = new Map();    // itemId -> native key on screen when it was queued
  const inflight = new Map(); // itemId -> that key, while the request runs
  let cacheUser = null;
  let scanTimer = null;
  let fetchTimer = null;
  let wakeTimer = null;
  let requests = 0;
  let failures = 0;

  function api() {
    const client = window.ApiClient;
    return client && typeof client.getCurrentUserId === 'function' && client.getCurrentUserId() ? client : null;
  }

  function nativeOf(el) {
    return el.classList.contains('playedIndicator')
      ? { kind: 'done', text: '' }
      : { kind: 'count', text: el.textContent || '' };
  }

  function setBadge(el, badge) {
    if (!badge) return clearBadge(el);
    if (el.classList.contains('countIndicator') && !el.dataset.pb && !el.style.getPropertyValue('--pb-fs')) {
      el.style.setProperty('--pb-fs', getComputedStyle(el).fontSize); // native size, before it is zeroed
    }
    if (el.dataset.pb !== badge.text) el.dataset.pb = badge.text;
  }

  function clearBadge(el) {
    if (el.dataset.pb !== undefined) delete el.dataset.pb;
  }

  function reset() {
    cache.clear();
    failedAt.clear();
    queue.clear();
    document.querySelectorAll('[data-pb]').forEach(clearBadge);
  }

  /** Badge one native indicator and queue its item when decide() asks. Returns when to re-check (or Infinity). */
  function scanIndicator(el, now) {
    if (el.classList.contains('childCountIndicator')) return Infinity;
    const card = el.closest('[data-id][data-type]');
    if (!card || !TYPES.has(card.dataset.type)) return Infinity;
    const id = card.dataset.id;
    const native = nativeOf(el);
    const d = decide(cache.get(id), native, now);
    if (d.badge) setBadge(el, d.badge); else clearBadge(el);
    const backingOff = failedAt.has(id) && now - failedAt.get(id) < RETRY_MS;
    if (d.fetch && !inflight.has(id) && !backingOff) queue.set(id, nativeKey(native));
    return d.wakeAt || Infinity;
  }

  function scan() {
    scanTimer = null;
    const client = api();
    if (!client) return;
    const user = client.getCurrentUserId();
    if (user !== cacheUser) { reset(); cacheUser = user; }
    const now = Date.now();
    let wakeAt = Infinity;
    for (const el of document.querySelectorAll('.countIndicator, .playedIndicator')) {
      wakeAt = Math.min(wakeAt, scanIndicator(el, now));
    }
    if (queue.size && !fetchTimer) fetchTimer = setTimeout(fetchQueued, DEBOUNCE_MS);
    if (wakeAt < Infinity) {
      clearTimeout(wakeTimer);
      wakeTimer = setTimeout(scheduleScan, Math.max(0, wakeAt - now) + 50);
    }
  }

  function scheduleScan() {
    if (!scanTimer) scanTimer = setTimeout(scan, DEBOUNCE_MS);
  }

  async function fetchQueued() {
    fetchTimer = null;
    const client = api();
    const asked = new Map(queue);
    const ids = Array.from(asked.keys());
    queue.clear();
    if (!client) return;
    const user = client.getCurrentUserId();
    for (let i = 0; i < ids.length; i += BATCH) {
      const chunk = ids.slice(i, i + BATCH);
      chunk.forEach((id) => inflight.set(id, asked.get(id)));
      requests++;
      try {
        const res = await client.getJSON(client.getUrl('Items', {
          userId: user, ids: chunk.join(','), fields: 'RecursiveItemCount',
          enableImages: false, enableUserData: true,
        }));
        if (user !== cacheUser) continue; // user switched while waiting
        const now = Date.now();
        const seen = new Set();
        for (const item of (res && res.Items) || []) {
          seen.add(item.Id);
          cache.set(item.Id, {
            total: item.RecursiveItemCount, unplayed: (item.UserData || {}).UnplayedItemCount,
            at: now, askedFor: inflight.get(item.Id),
          });
          failedAt.delete(item.Id);
        }
        chunk.forEach((id) => { if (!seen.has(id)) failedAt.set(id, now); });
      } catch (err) {
        failures++;
        const now = Date.now();
        chunk.forEach((id) => failedAt.set(id, now));
        if (failures <= 3) console.debug('[progress-badge] lookup failed:', err && (err.message || err.status || err));
      } finally {
        chunk.forEach((id) => inflight.delete(id));
      }
    }
    scan();
  }

  function start() {
    if (!document.getElementById('pb-style')) {
      const style = document.createElement('style');
      style.id = 'pb-style';
      style.textContent = CSS;
      document.head.appendChild(style);
    }
    new MutationObserver(scheduleScan).observe(document.body, { childList: true, subtree: true, characterData: true });
    scheduleScan();
  }

  window.__progressBadge = {
    version: '2',
    scanNow: scan,
    reset,
    stats: () => ({ cached: cache.size, requests, failures }),
  };

  const startedAt = Date.now();
  (function waitForClient() {
    if (api() && document.body) return start();
    if (Date.now() - startedAt < 60000) setTimeout(waitForClient, 500);
  })();
})();
