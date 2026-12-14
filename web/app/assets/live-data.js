// live-data.js — Chargeur dynamique des donnees de veille
// Donnees chargees en direct via API authentifiee.
(function () {
  window.DATA = window.DATA || {
    user: { name: 'Veille BF', initials: 'BF' },
    lastUpdate: 'En direct',
    stats: { total: 0, open: 0, lots_count: 0, amount: '—' },
    sectors: [],
    authorities: [],
    bulletins: [],
    markets: [],
    communiques: [],
    ready: false
  };

  window.fmtAmount = function (n) {
    if (n == null || n === '') return 'N.C.';
    n = Number(n);
    if (isNaN(n) || n === 0) return 'N.C.';
    if (n >= 1e9) return (n / 1e9).toLocaleString('fr-FR', { maximumFractionDigits: 2 }) + ' Md FCFA';
    if (n >= 1e6) return (n / 1e6).toLocaleString('fr-FR', { maximumFractionDigits: 1 }) + ' M FCFA';
    return n.toLocaleString('fr-FR') + ' FCFA';
  };

  window.fmtDate = function (iso) {
    if (!iso) return '—';
    if (String(iso).indexOf('-') > -1) {
      var p = String(iso).split('-');
      if (p.length === 3) return p[2] + '/' + p[1] + '/' + p[0];
    }
    return iso;
  };

  window.deadlineStatus = function (m) {
    if (!m) return { status: 'none', cls: 'neutral', icon: 'calendar', label: '—', text: '—', sub: '' };
    if (m.status === 'result') {
      return {
        status: 'result',
        cls: 'result',
        icon: 'badge-check',
        label: 'Résultat publié',
        text: 'Résultat publié',
        sub: m.pub_raw || (window.fmtDate ? window.fmtDate(m.pub) : '') || ''
      };
    }
    if (!m.deadline) {
      var isOldArchive = m.status === 'closed' || (m.pub && m.pub < '2026-11-01');
      if (isOldArchive) {
        var yr = m.pub ? m.pub.slice(0, 4) : 'Archive';
        return { status: 'closed', cls: 'closed', icon: 'lock', label: 'Clôturé', text: 'Clôturé', sub: 'Archive ' + yr, daysLeft: -365 };
      }
      return { status: 'none', cls: 'neutral', icon: 'calendar', label: 'Dépôt selon le dossier', text: 'Dépôt selon le dossier', sub: 'Date non précisée' };
    }

    var targetMs = null;
    if (m.deadline_full) {
      targetMs = new Date(m.deadline_full).getTime();
    } else {
      var hm = ('' + (m.deadline_time || '09:00 TU')).match(/(\d{1,2})\s*[:hH]\s*(\d{2})/);
      var hh = hm ? parseInt(hm[1], 10) : 9;
      var mm = hm ? parseInt(hm[2], 10) : 0;
      var parts = ('' + m.deadline).split('-');
      if (parts.length === 3) {
        targetMs = Date.UTC(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10), hh, mm, 0);
      }
    }

    var dateStr = window.cleanVal ? window.cleanVal(m.deadline_raw, window.fmtDate(m.deadline)) : m.deadline;
    var timeStr = window.cleanVal ? window.cleanVal(m.deadline_time, '09:00 TU') : (m.deadline_time || '09:00 TU');

    if (!targetMs || isNaN(targetMs)) {
      return { status: 'open', cls: 'open', icon: 'calendar', label: 'Avant le ' + dateStr, text: 'Avant le ' + dateStr, sub: 'à ' + timeStr };
    }

    var diffMs = targetMs - Date.now();
    if (diffMs <= 0) {
      var passedDays = Math.floor(Math.abs(diffMs) / 86400000);
      var passedHours = Math.floor(Math.abs(diffMs) / 3600000);
      var subText = (passedDays === 0)
        ? 'Aujourd’hui à ' + timeStr + ' (il y a ' + Math.max(1, passedHours) + ' h)'
        : 'Le ' + dateStr + ' à ' + timeStr;
      return { status: 'closed', cls: 'closed', icon: 'lock', label: 'Dépôt clôturé', text: 'Dépôt clôturé', sub: subText, diffMs: diffMs, daysLeft: -Math.max(1, passedDays) };
    }

    var totalSecs = Math.floor(diffMs / 1000);
    var days = Math.floor(totalSecs / 86400);
    var hours = Math.floor((totalSecs % 86400) / 3600);
    var mins = Math.floor((totalSecs % 3600) / 60);

    if (days === 0) {
      return { status: 'urgent', cls: 'urgent', icon: 'triangle-alert', label: 'Clôture aujourd’hui !', text: 'Clôture aujourd’hui !', sub: 'Dans ' + (hours > 0 ? hours + ' h ' : '') + mins + ' min (à ' + timeStr + ')', diffMs: diffMs, daysLeft: 0, hoursLeft: hours, minsLeft: mins };
    }
    if (days <= 3) {
      return { status: 'urgent', cls: 'urgent', icon: 'clock', label: 'Plus que ' + days + ' j ' + hours + ' h', text: 'Plus que ' + days + ' j ' + hours + ' h', sub: 'Avant le ' + dateStr + ' à ' + timeStr, diffMs: diffMs, daysLeft: days, hoursLeft: hours, minsLeft: mins };
    }
    if (days <= 10) {
      return { status: 'soon', cls: 'soon', icon: 'clock', label: 'Avant le ' + dateStr, text: 'Avant le ' + dateStr, sub: 'J-' + days + ' (à ' + timeStr + ')', diffMs: diffMs, daysLeft: days };
    }
    return { status: 'open', cls: 'open', icon: 'calendar', label: 'Avant le ' + dateStr, text: 'Avant le ' + dateStr, sub: 'à ' + timeStr, diffMs: diffMs, daysLeft: days };
  };

  window.daysLeft = function (target, optTime) {
    if (!target) return null;
    if (typeof target === 'object') {
      var st = window.deadlineStatus ? window.deadlineStatus(target) : null;
      if (st) {
        if (st.status === 'result' || st.status === 'none') return null;
        if (st.status === 'closed') return st.daysLeft != null ? st.daysLeft : -1;
        return st.daysLeft != null ? st.daysLeft : 0;
      }
    }
    var p = ('' + (typeof target === 'object' ? target.deadline : target)).split('-');
    if (p.length !== 3) return null;
    var hm = ('' + (optTime || (typeof target === 'object' ? target.deadline_time : null) || '09:00 TU')).match(/(\d{1,2})\s*[:hH]\s*(\d{2})/);
    var hh = hm ? parseInt(hm[1], 10) : 9;
    var mm = hm ? parseInt(hm[2], 10) : 0;
    var tMs = Date.UTC(parseInt(p[0], 10), parseInt(p[1], 10) - 1, parseInt(p[2], 10), hh, mm, 0);
    var diffMs = tMs - Date.now();
    if (diffMs <= 0) return Math.floor(diffMs / 86400000);
    return Math.ceil(diffMs / 86400000);
  };

  var _bootPromise = null;
  var _resPromise = null;
  var BOOT_CACHE_KEY = 'vbf_bootstrap_v1';
  var RES_CACHE_KEY = 'vbf_resultats_v1';
  var CACHE_TTL_MS = 180000;

  function _readSessCache(key) {
    try {
      var raw = sessionStorage.getItem(key);
      if (!raw) return null;
      var obj = JSON.parse(raw);
      return (obj && obj.data) ? obj : null;
    } catch (_) { return null; }
  }

  function _writeSessCache(key, data) {
    try {
      sessionStorage.setItem(key, JSON.stringify({ ts: Date.now(), data: data }));
    } catch (_) {}
  }

  function syncSidebarStats(data) {
    var box = document.querySelector('.sidebar-db-status');
    if (!box || !data || !data.stats) return;
    var s = data.stats;
    var divs = box.querySelectorAll('div');
    if (divs[0]) divs[0].innerHTML = '<i data-icon="sparkles" data-size="14"></i> À jour ' + (data.lastUpdate ? '· ' + ('' + data.lastUpdate).split(' ')[0] : '');
    if (divs[1]) divs[1].textContent = (s.total || 0).toLocaleString('fr-FR') + ' marchés · ' + ((data.sectors && data.sectors.length) || 13) + ' secteurs';
    if (divs[2]) divs[2].textContent = s.amount || '—';
    if (window.renderIcons) window.renderIcons(box);
  }

  function ensureAuth() {
    if (!window.VBF || !window.VBF.me) return Promise.resolve(null);
    return window.VBF.me();
  }

  function _isPaidUser(u) {
    return !!(u && u.plan_id && u.plan_id !== 'gratuit');
  }

  function _clearDataCaches() {
    try {
      sessionStorage.removeItem(BOOT_CACHE_KEY);
      sessionStorage.removeItem(RES_CACHE_KEY);
    } catch (_) {}
  }

  function _fetchBootstrap(canCache) {
    return fetch('/api/data/bootstrap', { credentials: 'include' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (d) {
        window.DATA = Object.assign(window.DATA || {}, d || {}, { ready: true });
        if (canCache) _writeSessCache(BOOT_CACHE_KEY, window.DATA);
        else _clearDataCaches();
        syncSidebarStats(window.DATA);
        return window.DATA;
      });
  }

  function ready(force) {
    if (_bootPromise && !force) return _bootPromise;
    _bootPromise = ensureAuth().then(function (u) {
      if (!u) { _clearDataCaches(); return null; }
      var canCache = _isPaidUser(u);
      if (!canCache) {
        _clearDataCaches();
        return _fetchBootstrap(false).catch(function () { return window.DATA; });
      }
      if (!force) {
        var cached = _readSessCache(BOOT_CACHE_KEY);
        if (cached && cached.data && cached.data.ready) {
          window.DATA = Object.assign(window.DATA || {}, cached.data, { ready: true });
          syncSidebarStats(window.DATA);
          if ((Date.now() - (cached.ts || 0)) > CACHE_TTL_MS) {
            _fetchBootstrap(true).catch(function () {});
          }
          return window.DATA;
        }
      }
      return _fetchBootstrap(true).catch(function () {
        return window.DATA;
      });
    });
    return _bootPromise;
  }

  function getItem(tok) {
    if (!tok) return ready().then(function (D) { return (D && D.markets && D.markets[0]) || null; });
    if (window.DATA && window.DATA.ready) {
      var hit = (window.DATA.markets || []).filter(function (x) { return x.tok === tok; })[0]
        || (window.DATA.communiques || []).filter(function (x) { return x.tok === tok; })[0];
      if (hit) return Promise.resolve(hit);
    }
    return ensureAuth().then(function (u) {
      if (!u) return null;
      if (_isPaidUser(u)) {
        var cached = _readSessCache(BOOT_CACHE_KEY);
        if (cached && cached.data) {
          var cHit = (cached.data.markets || []).filter(function (x) { return x.tok === tok; })[0]
            || (cached.data.communiques || []).filter(function (x) { return x.tok === tok; })[0];
          if (cHit) return cHit;
        }
      }
      return fetch('/api/data/item?t=' + encodeURIComponent(tok), { credentials: 'include' })
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        })
        .catch(function () {
          return ready().then(function (D) {
            D = D || {};
            return (D.markets || []).filter(function (x) { return x.tok === tok; })[0]
              || (D.communiques || []).filter(function (x) { return x.tok === tok; })[0]
              || null;
          });
        });
    });
  }

  function _fetchResultats(canCache) {
    return fetch('/api/data/resultats-live', { credentials: 'include' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (dr) {
        window.DATA_RESULTATS = dr;
        if (canCache) _writeSessCache(RES_CACHE_KEY, dr);
        else _clearDataCaches();
        return dr;
      });
  }

  function resultats(force) {
    if (_resPromise && !force) return _resPromise;
    _resPromise = ensureAuth().then(function (u) {
      if (!u) { _clearDataCaches(); return { resultats: [], entreprises: [], stats: {}, ready: false }; }
      var canCache = _isPaidUser(u);
      if (!canCache) {
        _clearDataCaches();
        return _fetchResultats(false).catch(function () {
          return { resultats: [], entreprises: [], stats: {}, ready: false };
        });
      }
      if (!force) {
        var cached = _readSessCache(RES_CACHE_KEY);
        if (cached && cached.data && cached.data.ready !== false) {
          window.DATA_RESULTATS = cached.data;
          if ((Date.now() - (cached.ts || 0)) > CACHE_TTL_MS) {
            _fetchResultats(true).catch(function () {});
          }
          return cached.data;
        }
      }
      return _fetchResultats(true).catch(function () {
        return { resultats: [], entreprises: [], stats: {}, ready: false };
      });
    });
    return _resPromise;
  }

  window.VBF_LIVE = { ready: ready, resultats: resultats, getItem: getItem };
})();
