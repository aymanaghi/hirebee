/* Public, same-origin job feed. No credentials or external API calls in the browser. */
(function () {
  'use strict';
  var PAGE = 30;
  var TTL = 2 * 86400;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function safeUrl(value) {
    if (typeof value !== 'string' || /[\s\\]/.test(value)) return '';
    try {
      var u = new URL(value);
      return u.protocol === 'https:' && !u.username && !u.password ? value : '';
    } catch (_) { return ''; }
  }
  function ago(ts, now) {
    if (!Number.isFinite(ts) || ts <= 0) return 'date unavailable';
    var s = Math.max(0, (now || Date.now() / 1000) - ts);
    if (s < 3600) return Math.max(1, Math.floor(s / 60)) + ' min ago';
    if (s < 86400) return Math.floor(s / 3600) + ' h ago';
    var d = Math.floor(s / 86400);
    return d === 1 ? 'yesterday' : d + ' days ago';
  }
  function validJob(j, now, updated) {
    return j && typeof j === 'object' &&
      ['id', 't', 'c', 'l', 'f', 's'].every(function (key) {
        return typeof j[key] === 'string' && j[key].trim();
      }) &&
      /^[A-Za-z0-9_-]{1,60}$/.test(j.id) && safeUrl(j.u) &&
      Number.isFinite(j.d) && j.d > 0 && j.d <= now &&
      Number.isFinite(j.expires_at) && j.expires_at > now &&
      j.expires_at <= updated + TTL &&
      ((j.r === true && !j.lb && !j.g && ['worldwide', 'lebanon'].includes(j.eligibility)) ||
        (j.lb === true && !j.g && !j.r) || (j.g === true && !j.lb && !j.r));
  }
  function prepareFeed(feed, now) {
    if (!feed || feed.schema_version !== 1 || !Array.isArray(feed.jobs)) throw new Error('Invalid job feed');
    if (feed.status === 'not_scanned' && feed.updated === null && feed.jobs.length === 0) {
      return { status: 'not_scanned', jobs: [], updated: null };
    }
    if (feed.status !== 'ok' || !Number.isFinite(feed.updated) || feed.updated <= 0 || feed.updated > now + 60) {
      throw new Error('Invalid scan status');
    }
    if (now - feed.updated >= TTL) return { status: 'stale', jobs: [], updated: feed.updated };
    var seen = new Set();
    var jobs = feed.jobs.filter(function (j) {
      if (!validJob(j, now, feed.updated) || seen.has(j.id)) return false;
      seen.add(j.id);
      return true;
    }).sort(function (a, b) { return b.d - a.d; });
    return { status: 'ok', jobs: jobs, updated: feed.updated };
  }
  function matches(j, state) {
    if (state.where === 'lb' && !j.lb) return false;
    if (state.where === 'remote' && !j.r) return false;
    if (state.where === 'gulf' && !j.g) return false;
    if (state.field && j.f !== state.field) return false;
    var hay = [j.t, j.c, j.l, j.f, j.employment_type].join(' ').toLowerCase();
    return state.q.toLowerCase().split(/\s+/).filter(Boolean).every(function (word) {
      return hay.includes(word);
    });
  }
  function card(j, bot, now) {
    var url = safeUrl(j.u);
    var sourceUrl = safeUrl(j.source_url) || url;
    // Ingested IDs are not known to the separate Telegram bot yet.
    var tailor = j.tailor_ready === true && /^[A-Za-z0-9_]+$/.test(bot) ?
      'https://t.me/' + bot + '?start=job_' + encodeURIComponent(j.id) : '';
    var where = j.lb ? '<span class="pill b">In Lebanon</span>' :
      j.g ? '<span class="pill p">Gulf · relocation</span>' :
      '<span class="pill g">' + (j.eligibility === 'lebanon' ? 'Lebanon compatible (source)' : 'Worldwide listed') + '</span>';
    var fresh = now - j.d < 86400 ? '<span class="pill">New</span>' : '';
    var type = typeof j.employment_type === 'string' && j.employment_type ?
      '<span class="pill n">' + esc(j.employment_type) + '</span>' : '';
    var salary = typeof j.salary === 'string' && j.salary ? ' · ' + esc(j.salary) : '';
    var title = url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(j.t) + '</a>' : esc(j.t);
    return '<li class="job"><div class="job-body"><h3>' + title + '</h3>' +
      '<p class="job-meta">' + esc(j.c) + ' · ' + esc(j.l) + salary + '</p>' +
      '<p class="job-tags">' + where + fresh + '<span class="pill n">' + esc(j.f) + '</span>' + type + '</p>' +
      '<p class="job-src">via ' + (sourceUrl ? '<a href="' + esc(sourceUrl) + '" target="_blank" rel="noopener noreferrer">' + esc(j.s) + '</a>' : esc(j.s)) +
      ' · ' + ago(j.d, now) + (j.r ? ' · Location reported by source' : '') + '</p></div>' +
      '<div class="job-actions">' +
      (tailor ? '<a class="btn yellow small" href="' + esc(tailor) + '">Tailor my CV</a>' : '') +
      (url ? '<a class="btn yellow small" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">View job<span aria-hidden="true">&nbsp;↗</span></a>' : '') +
      '</div></li>';
  }

  // Test pure functions without requiring a browser or external dependencies.
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { prepareFeed: prepareFeed, matches: matches, card: card, safeUrl: safeUrl, ago: ago };
    return;
  }

  var C = window.HIREBEE || {};
  var bot = (C.botUsername || '').replace(/^@/, '');
  function load() {
    return fetch('jobs.json?v=' + Math.floor(Date.now() / 300000), { cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (feed) { return prepareFeed(feed, Date.now() / 1000); });
  }

  var latest = document.getElementById('latest-jobs');
  if (latest) {
    load().then(function (feed) {
      if (feed.status !== 'ok' || !feed.jobs.length) return;
      var local = feed.jobs.filter(function (j) { return j.lb; }).slice(0, 3);
      var other = feed.jobs.filter(function (j) { return !j.lb; }).slice(0, 6 - local.length);
      var pick = local.concat(other).sort(function (a, b) { return b.d - a.d; });
      latest.querySelector('ol').innerHTML = pick.map(function (j) { return card(j, bot, Date.now() / 1000); }).join('');
      latest.querySelector('[data-job-count]').textContent = feed.jobs.length.toLocaleString('en');
      latest.hidden = false;
    }).catch(function () { /* Keep empty or unavailable feed hidden. */ });
    return;
  }

  var list = document.getElementById('list');
  if (!list) return;
  var $ = function (id) { return document.getElementById(id); };
  var params = new URLSearchParams(location.search);
  var state = {
    all: [], shown: PAGE, q: params.get('q') || '', field: params.get('field') || '',
    where: ['lb', 'remote', 'gulf'].includes(params.get('where')) ? params.get('where') : 'all',
    status: 'loading', updated: null
  };
  $('q').value = state.q;
  function syncUrl() {
    var p = new URLSearchParams();
    if (state.q) p.set('q', state.q);
    if (state.where !== 'all') p.set('where', state.where);
    if (state.field) p.set('field', state.field);
    history.replaceState(null, '', location.pathname + (p.toString() ? '?' + p : ''));
  }
  function render() {
    var now = Date.now() / 1000;
    if (state.status === 'ok' && now - state.updated >= TTL) state.status = 'stale';
    var available = state.status === 'ok' ? state.all.filter(function (j) { return j.expires_at > now; }) : [];
    var hits = available.filter(function (j) { return matches(j, state); });
    list.innerHTML = hits.slice(0, state.shown).map(function (j) { return card(j, bot, now); }).join('');
    $('count').textContent = state.status === 'ok' ? hits.length.toLocaleString('en') + (hits.length === 1 ? ' job' : ' jobs') : '';
    $('more').hidden = hits.length <= state.shown;
    $('empty').hidden = state.status === 'loading' || hits.length > 0;
    $('retry').hidden = !['stale', 'error', 'not_scanned'].includes(state.status);
    if (state.status === 'not_scanned') {
      $('jobs-summary').textContent = 'The job feed is being set up.';
      $('empty-title').textContent = 'No job scan has been published yet';
      $('empty-text').textContent = 'Check back after the first refresh. No sample vacancies are shown as real jobs.';
    } else if (state.status === 'stale') {
      $('jobs-summary').textContent = 'The latest snapshot is out of date.';
      $('empty-title').textContent = 'Waiting for a fresh scan';
      $('empty-text').textContent = 'Older listings are hidden until the feed is refreshed.';
    } else if (state.status === 'error') {
      $('jobs-summary').textContent = 'Job feed temporarily unavailable.';
      $('empty-title').textContent = 'Could not load jobs';
      $('empty-text').textContent = 'Try refreshing the feed in a moment.';
    } else if (state.status === 'ok') {
      var local = available.filter(function (j) { return j.lb; }).length;
      var gulf = available.filter(function (j) { return j.g; }).length;
      $('jobs-summary').textContent = available.length.toLocaleString('en') + ' recent listings · ' +
        (available.length - local - gulf) + ' remote · ' + local + ' in Lebanon' +
        (gulf ? ' · ' + gulf + ' in the Gulf' : '') + ' · Updated ' + ago(state.updated, now) + '.';
      $('empty-title').textContent = available.length ? 'No jobs match that search' : 'No eligible listings in this scan';
      $('empty-text').textContent = available.length ? 'Try another word, or clear the filters.' : 'Check back after the next refresh.';
    }
    document.querySelectorAll('.seg button[data-where]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.where === state.where));
    });
    syncUrl();
  }
  var timer;
  $('q').addEventListener('input', function (e) {
    clearTimeout(timer);
    timer = setTimeout(function () { state.q = e.target.value.trim(); state.shown = PAGE; render(); }, 150);
  });
  document.querySelectorAll('.seg button[data-where]').forEach(function (b) {
    b.addEventListener('click', function () { state.where = b.dataset.where; state.shown = PAGE; render(); });
  });
  $('field').addEventListener('change', function (e) { state.field = e.target.value; state.shown = PAGE; render(); });
  $('more').addEventListener('click', function () { state.shown += PAGE; render(); });
  function refresh() {
    state.status = 'loading';
    state.all = [];
    $('jobs-summary').textContent = 'Loading jobs…';
    render();
    load().then(function (feed) {
      state.all = feed.jobs;
      state.status = feed.status;
      state.updated = feed.updated;
      var fields = Object.create(null);
      state.all.forEach(function (j) { fields[j.f] = (fields[j.f] || 0) + 1; });
      var sel = $('field');
      sel.length = 1;
      Object.keys(fields).sort(function (a, b) { return fields[b] - fields[a] || a.localeCompare(b); })
        .forEach(function (f) {
          var o = document.createElement('option');
          o.value = f; o.textContent = f + ' (' + fields[f] + ')';
          sel.appendChild(o);
        });
      if (state.field && !fields[state.field]) state.field = '';
      sel.value = state.field;
      render();
    }).catch(function () {
      state.status = 'error';
      render();
    });
  }
  $('retry').addEventListener('click', refresh);
  refresh();
  // A tab left open should stop showing expired listings, too.
  setInterval(render, 60000);
})();
