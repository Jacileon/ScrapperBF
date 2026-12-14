// session.js — client API + session partagée pour tout le front Veille BF.
// Expose window.VBF : appels API (cookies inclus), utilisateur courant, helpers d'offre.
(function(){
  var ORDER = ['gratuit','pro','entreprise'];

  function api(path, opts){
    opts = opts || {};
    var cfg = {
      method: opts.method || (opts.body ? 'POST' : 'GET'),
      credentials: 'include',
      headers: Object.assign({'Content-Type':'application/json'}, opts.headers||{})
    };
    if (opts.body !== undefined && opts.body !== null) cfg.body = JSON.stringify(opts.body);
    return fetch(path, cfg).then(function(r){
      var ct = r.headers.get('content-type')||'';
      var parse = ct.indexOf('application/json') > -1 ? r.json() : r.text();
      return parse.then(function(data){
        if (!r.ok){ var e = new Error('HTTP '+r.status); e.status=r.status; e.data=data; throw e; }
        return data;
      });
    });
  }

  var _mePromise = null;
  var ME_CACHE_KEY = 'vbf_me_v1';
  var ME_TTL_MS = 60000;

  function _readMeCache(){
    try {
      var raw = sessionStorage.getItem(ME_CACHE_KEY);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      if (!parsed || !parsed.ts) return null;
      return parsed;
    } catch (_) { return null; }
  }
  function _writeMeCache(u){
    try {
      if (u) sessionStorage.setItem(ME_CACHE_KEY, JSON.stringify({ ts: Date.now(), user: u }));
      else sessionStorage.removeItem(ME_CACHE_KEY);
    } catch (_) {}
  }

  function me(force){
    if (_mePromise && !force) return _mePromise;
    if (!force) {
      var cached = _readMeCache();
      if (cached && cached.user) {
        if ((Date.now() - cached.ts) > ME_TTL_MS) {
          api('/api/auth/me').then(function(d){ _writeMeCache(d && d.user); }).catch(function(){});
        }
        _mePromise = Promise.resolve(cached.user);
        return _mePromise;
      }
    }
    _mePromise = api('/api/auth/me').then(function(d){
      var u = d && d.user ? d.user : null;
      _writeMeCache(u);
      return u;
    }).catch(function(){ return null; });
    return _mePromise;
  }

  function planRank(id){ var i = ORDER.indexOf((id||'gratuit')); return i < 0 ? 0 : i; }
  function hasFeature(user, feat){ return !!(user && user.plan && user.plan.features && user.plan.features[feat]); }
  function planAtLeast(user, min){ return planRank(user && user.plan_id) >= planRank(min); }

  function logout(){
    return api('/api/auth/logout', {method:'POST', body:{}}).then(function(){
      _mePromise = null;
      try {
        sessionStorage.removeItem(ME_CACHE_KEY);
        sessionStorage.removeItem('vbf_bootstrap_v1');
        sessionStorage.removeItem('vbf_resultats_v1');
      } catch (_) {}
      location.href = '/accueil';
    });
  }

  function fmtFcfa(n){
    n = Number(n)||0;
    return n.toLocaleString('fr-FR') + ' FCFA';
  }

  // Protège l'accès à une page : si l'utilisateur n'a pas la capacité, affiche un
  // écran d'invitation à l'upgrade par-dessus le contenu. Renvoie une promesse -> user|null.
  function gate(feature, opts){
    opts = opts || {};
    return me().then(function(user){
      if (!user){ // non connecté
        showOverlay({
          titre: 'Connectez-vous pour continuer',
          texte: 'Cette section est réservée aux membres. Connectez-vous ou créez un compte gratuit.',
          actions: '<a class="button" href="/connexion">Se connecter</a>'
               + '<a class="button ghost" href="/inscription">Créer un compte</a>'
        });
        return null;
      }
      if (hasFeature(user, feature)) return user;
      showOverlay({
        titre: (opts.titre || 'Passez à une offre supérieure'),
        texte: (opts.texte || "Cette fonctionnalité est incluse dans les offres Pro et Entreprise."),
        actions: '<a class="button" href="/tarifs">Voir les offres</a>'
             + '<a class="button ghost" href="/tableau-de-bord">Retour au tableau de bord</a>'
      });
      return null;
    });
  }

  function showOverlay(o){
    var el = document.createElement('div');
    el.className = 'vbf-gate-overlay';
    el.innerHTML =
      '<div class="vbf-gate-card">'
      + '<div class="vbf-gate-ico"><i data-icon="lock" data-size="28"></i></div>'
      + '<h2>'+o.titre+'</h2><p>'+o.texte+'</p>'
      + '<div class="vbf-gate-actions">'+o.actions+'</div>'
      + '</div>';
    document.body.appendChild(el);
    if (window.renderIcons) window.renderIcons(el);
  }

  function toast(msg, isError) {
    var host = document.getElementById('vbf-toast-host');
    if (!host) {
      host = document.createElement('div');
      host.id = 'vbf-toast-host';
      host.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:9999;display:flex;flex-direction:column;gap:8px;max-width:360px;';
      document.body.appendChild(host);
    }
    var item = document.createElement('div');
    item.textContent = msg;
    item.style.cssText = 'padding:11px 15px;border-radius:10px;font-size:13.5px;font-weight:600;box-shadow:0 10px 25px rgba(0,0,0,.18);color:#fff;background:' + (isError ? '#dc2626' : '#15603d') + ';transition:opacity .2s;';
    host.appendChild(item);
    setTimeout(function () { item.style.opacity = '0'; setTimeout(function () { item.remove(); }, 220); }, 3400);
  }

  function _openModal(opts) {
    return new Promise(function (resolve) {
      var bg = document.createElement('div');
      bg.style.cssText = 'position:fixed;inset:0;z-index:10000;background:rgba(15,23,42,.55);backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;padding:16px;';
      var card = document.createElement('div');
      card.style.cssText = 'width:100%;max-width:420px;background:var(--surface,#fff);color:var(--ink,#0f172a);border:1px solid var(--line,#e2e8f0);border-radius:14px;padding:20px;box-shadow:0 20px 45px rgba(0,0,0,.22);';
      var titleEl = document.createElement('h3');
      titleEl.textContent = opts.title || 'Confirmation';
      titleEl.style.cssText = 'margin:0 0 8px;font-size:16px;font-weight:700;';
      var msgEl = document.createElement('p');
      msgEl.textContent = opts.message || '';
      msgEl.style.cssText = 'margin:0 0 14px;font-size:13.5px;color:var(--muted,#64748b);line-height:1.5;';
      card.appendChild(titleEl);
      if (opts.message) card.appendChild(msgEl);

      var inputEl = null;
      if (opts.input) {
        inputEl = document.createElement(opts.multiline ? 'textarea' : 'input');
        if (!opts.multiline) inputEl.type = 'text';
        inputEl.value = opts.defaultValue || '';
        inputEl.placeholder = opts.placeholder || '';
        inputEl.style.cssText = 'width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid var(--line,#cbd5e1);border-radius:10px;background:var(--bg,#f8fafc);color:var(--ink,#0f172a);font-size:14px;margin-bottom:16px;' + (opts.multiline ? 'min-height:84px;resize:vertical;' : '');
        card.appendChild(inputEl);
      }

      var row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;';
      var cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'button secondary-button';
      cancelBtn.textContent = opts.cancelText || 'Annuler';
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'button' + (opts.danger ? ' danger-button' : ' primary-button');
      okBtn.textContent = opts.okText || 'Confirmer';
      if (opts.danger) okBtn.style.cssText = 'background:#dc2626;color:#fff;border-color:#dc2626;';

      function close(val) {
        bg.remove();
        resolve(val);
      }
      cancelBtn.addEventListener('click', function () { close(opts.input ? null : false); });
      okBtn.addEventListener('click', function () { close(opts.input ? inputEl.value : true); });
      bg.addEventListener('click', function (e) { if (e.target === bg) close(opts.input ? null : false); });
      card.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') close(opts.input ? null : false);
        if (e.key === 'Enter' && !opts.multiline) { e.preventDefault(); close(opts.input ? inputEl.value : true); }
      });

      row.appendChild(cancelBtn);
      row.appendChild(okBtn);
      card.appendChild(row);
      bg.appendChild(card);
      document.body.appendChild(bg);
      setTimeout(function () { (inputEl || okBtn).focus(); }, 10);
    });
  }

  function confirmModal(message, opts) {
    opts = opts || {};
    return _openModal({ title: opts.title || 'Confirmation', message: message, danger: !!opts.danger, okText: opts.okText || 'Confirmer', cancelText: opts.cancelText || 'Annuler' });
  }

  function promptModal(message, opts) {
    opts = opts || {};
    return _openModal({ title: opts.title || 'Saisie', message: message, input: true, multiline: !!opts.multiline, placeholder: opts.placeholder || '', defaultValue: opts.defaultValue || '', okText: opts.okText || 'Valider', cancelText: opts.cancelText || 'Annuler' });
  }

  function exportCsv(filename, headers, rows) {
    function cell(v) {
      var s = v === null || v === undefined ? '' : String(v);
      return '"' + s.replace(/"/g, '""').replace(/\r?\n/g, ' ') + '"';
    }
    var lines = [headers.map(cell).join(';')];
    (rows || []).forEach(function (r) { lines.push(r.map(cell).join(';')); });
    var blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename || 'export-veille-bf.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    toast('Export CSV téléchargé (' + (rows ? rows.length : 0) + ' ligne(s))');
  }

  // ------------------------------------------------------------------- //
  // Rendu lisible d'un texte source (avis / communiqué) nettoyé côté serveur.
  // L'entrée est un « Markdown léger » (titres `#`, listes `-`/`1.`, gras
  // `**…**`) où les vraies lignes wrappées ont déjà été recousues. On le
  // restitue en HTML structuré (titres, listes, paragraphes) au lieu d'un bloc
  // <pre> brut — tout le texte est échappé (sécurité XSS), seuls les éléments
  // de structure reconnus produisent des balises. Les lignes consécutives non
  // structurées (colonnes de tableaux OCR aplatis) sont conservées telles
  // quelles, séparées par <br>, pour rester lisibles sans être agglutinées.
  function _escDoc(s) {
    return (s == null ? '' : ('' + s)).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function _inlineMd(s) {
    return s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
            .replace(/__(.+?)__/g, '<strong>$1</strong>');
  }
  function renderDoc(text) {
    if (!text) return '';
    var lines = ('' + text).replace(/\r\n?/g, '\n').split('\n');
    var html = [], para = [], list = null;
    var reH = /^(#{1,6})\s+(.*)$/;
    var reBul = /^\s*(?:[-•*▪◦Ø]|o)\s+(.*)$/;
    var reNum = /^\s*(\d{1,2})[.)]\s+(.*)$/;
    var reHr = /^(-{3,}|={3,}|_{3,}|\*{3,})$/;
    function flushPara() {
      if (para.length) {
        html.push('<p style="margin:0 0 11px;line-height:1.65;color:var(--ink);word-break:break-word">' + para.join('<br>') + '</p>');
        para = [];
      }
    }
    function flushList() {
      if (list) {
        html.push('<' + list.tag + ' style="margin:0 0 11px;padding-left:22px;line-height:1.6;color:var(--ink)">' + list.items.join('') + '</' + list.tag + '>');
        list = null;
      }
    }
    function flushAll() { flushPara(); flushList(); }
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i].replace(/[ \t]+/g, ' ').trim();
      if (ln === '') { flushAll(); continue; }
      if (reHr.test(ln)) { flushAll(); html.push('<hr style="border:0;border-top:1px dashed var(--line);margin:12px 0">'); continue; }
      var mh = ln.match(reH);
      if (mh) {
        flushAll();
        var lvl = mh[1].length;
        var fs = lvl <= 1 ? 15.5 : 14;
        html.push('<div style="font-weight:700;font-size:' + fs + 'px;margin:16px 0 7px;color:var(--ink)">' + _inlineMd(_escDoc(mh[2])) + '</div>');
        continue;
      }
      var mb = ln.match(reBul);
      if (mb) {
        flushPara();
        if (!list || list.tag !== 'ul') { flushList(); list = { tag: 'ul', items: [] }; }
        list.items.push('<li style="margin:3px 0">' + _inlineMd(_escDoc(mb[1])) + '</li>');
        continue;
      }
      var mn = ln.match(reNum);
      if (mn) {
        flushPara();
        if (!list || list.tag !== 'ol') { flushList(); list = { tag: 'ol', items: [] }; }
        // value=N : conserve la numérotation officielle d'origine.
        list.items.push('<li value="' + _escDoc(mn[1]) + '" style="margin:4px 0">' + _inlineMd(_escDoc(mn[2])) + '</li>');
        continue;
      }
      flushList();
      para.push(_inlineMd(_escDoc(ln)));
    }
    flushAll();
    return html.join('');
  }

  window.VBF = {
    api: api, me: me, logout: logout,
    planRank: planRank, hasFeature: hasFeature, planAtLeast: planAtLeast,
    fmtFcfa: fmtFcfa, gate: gate, ORDER: ORDER,
    toast: toast, confirm: confirmModal, prompt: promptModal,
    exportCsv: exportCsv, renderDoc: renderDoc
  };
})();
