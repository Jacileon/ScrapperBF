// ============================================================
// Composants UI partagés — refonte conviviale (2026-11)
// Cartes marché, puces de secteur, échéances "Dépôt avant le…".
// Chargé après live-data.js + icons.js, avant le script de page.
// ============================================================
(function () {
  // Secteurs métier : mot-clé -> icône + couleur d'accent + libellé court
  var SEC = [
    { k: ['BTP', 'Construction', 'Génie'], icon: 'hammer', col: '#d97706', short: 'BTP & Construction' },
    { k: ['Santé', 'Médical', 'Pharmacie'], icon: 'heart-pulse', col: '#e11d48', short: 'Santé' },
    { k: ['Eau', 'Forages', 'Assainissement'], icon: 'droplet', col: '#0284c7', short: 'Eau & Forages' },
    { k: ['Informatique', 'Télécom'], icon: 'cpu', col: '#7c3aed', short: 'Informatique' },
    { k: ['Véhicules', 'Transports', 'Hydrocarbures', 'Carburant'], icon: 'truck', col: '#ea580c', short: 'Transport' },
    { k: ['Énergie', 'lectricité'], icon: 'zap', col: '#ca8a04', short: 'Énergie' },
    { k: ['Mobilier', 'Bureau'], icon: 'armchair', col: '#c026d3', short: 'Mobilier' },
    { k: ['Agréments', 'Répertoires', 'Fournisseurs'], icon: 'clipboard-list', col: '#0d9488', short: 'Agréments' },
    { k: ['Gardiennage', 'Sécurité'], icon: 'shield', col: '#64748b', short: 'Sécurité' },
    { k: ['Études', 'Audit', 'Conseil'], icon: 'chart-no-axes-column', col: '#4f46e5', short: 'Études & Conseil' },
    { k: ['Agriculture', 'Élevage', 'Forêt'], icon: 'sprout', col: '#16a34a', short: 'Agriculture' },
    { k: ['Restauration', 'Événementiel'], icon: 'utensils', col: '#db2777', short: 'Restauration' },
    { k: ['Services Généraux', 'Divers'], icon: 'package', col: '#64748b', short: 'Services divers' }
  ];
  var DEF = { icon: 'tag', col: '#15603d', short: 'Marché public' };

  window.sectorMeta = function (name) {
    if (!name) return DEF;
    for (var i = 0; i < SEC.length; i++) { for (var j = 0; j < SEC[i].k.length; j++) { if (name.indexOf(SEC[i].k[j]) > -1) return SEC[i]; } }
    return DEF;
  };

  window.typeCls = function (t, subType) {
    if (t === 'COM') {
      var st = (subType || '').toUpperCase();
      if (st === 'ANNULATION') return 'type-com-danger';
      if (st === 'REPORT_DELAI' || st === 'REPORT_DE_DATE') return 'type-com-warn';
      if (st === 'DECISION_ARCOP') return 'type-com-arcop';
      return 'type-com';
    }
    return t === 'AO' ? 'type-tender' : ((t === 'RP' || t === 'result') ? 'type-result' : 'type-price');
  };

  window.cleanVal = function (v, fb) {
    if (v == null) return fb || '—';
    var s = ('' + v).trim(), l = s.toLowerCase();
    if (!s || l === 'null' || l === 'none' || l === 'undefined') return fb || '—';
    return s;
  };

  // Information d'échéance et horodatage réglementaire précis
  window.deadlineInfo = function (m) {
    if (window.deadlineStatus) return window.deadlineStatus(m);
    if (m.status === 'result') return { cls: 'result', icon: 'badge-check', text: 'Résultat publié', label: 'Résultat publié', sub: (m.deadline ? window.fmtDate(m.deadline) : '') };
    if (!m.deadline) return { cls: 'neutral', icon: 'calendar', text: 'Dépôt selon le dossier', label: 'Dépôt selon le dossier', sub: '' };
    var d = window.daysLeft(m), dateStr = window.cleanVal(m.deadline_raw, window.fmtDate(m.deadline));
    if (d < 0) return { cls: 'closed', icon: 'lock', text: 'Dépôt clôturé', label: 'Dépôt clôturé', sub: 'le ' + dateStr };
    if (d === 0) return { cls: 'urgent', icon: 'triangle-alert', text: 'Clôture aujourd’hui !', label: 'Clôture aujourd’hui !', sub: dateStr };
    if (d <= 3) return { cls: 'urgent', icon: 'clock', text: 'Plus que ' + d + ' jour' + (d > 1 ? 's' : ''), label: 'Plus que ' + d + ' jour' + (d > 1 ? 's' : ''), sub: '· ' + dateStr };
    if (d <= 10) return { cls: 'soon', icon: 'clock', text: 'Avant le ' + dateStr, label: 'Avant le ' + dateStr, sub: 'J-' + d };
    return { cls: 'open', icon: 'calendar', text: 'Avant le ' + dateStr, label: 'Avant le ' + dateStr, sub: '' };
  };
  window.deadlinePill = function (m) {
    var i = window.deadlineInfo(m);
    var txt = i.label || i.text || 'Échéance';
    var fullTooltip = txt + (i.sub ? ' — ' + i.sub : '');
    var badgeHtml = txt;

    // Rendu compact et élégant pour éviter les débordements sur les cartes étroites
    if (i.cls === 'urgent' && (i.daysLeft === 0 || (i.diffMs > 0 && i.daysLeft <= 0))) {
      var h = i.hoursLeft != null ? i.hoursLeft : (i.diffMs ? Math.floor((i.diffMs % 86400000) / 3600000) : 0);
      var mn = i.minsLeft != null ? i.minsLeft : (i.diffMs ? Math.floor((i.diffMs % 3600000) / 60000) : 0);
      badgeHtml = 'Clôture dans ' + (h > 0 ? h + 'h ' : '') + mn + 'm';
    } else if (i.sub) {
      badgeHtml += ' <em>' + i.sub + '</em>';
    }
    return '<span class="deadline-pill ' + i.cls + '" title="' + fullTooltip.replace(/"/g, '&quot;') + '"><i data-icon="' + i.icon + '" data-size="13"></i> ' + badgeHtml + '</span>';
  };

  window.sectorChip = function (name) {
    if (!name) return '';
    var s = window.sectorMeta(name);
    return '<span class="sector-chip" style="--sec:' + s.col + '"><i data-icon="' + s.icon + '" data-size="12"></i> ' + s.short + '</span>';
  };

  window.marketAmount = function (m) {
    if (m.amount) return '<span class="mk-card-amount">' + window.fmtAmount(m.amount) + '</span>';
    var n = (m.detail_lots && m.detail_lots.length) || m.lots || 1;
    if (m.caution) {
      var ctn = window.fmtAmount(m.caution);
      return '<span class="mk-card-amount" title="Caution d\'offre exigée : ' + ctn + '">' + (n > 1 ? n + ' lots' : 'Au dossier') + '<small style="color:var(--brand);font-weight:600">Ctn: ' + ctn + '</small></span>';
    }
    if (n > 1) return '<span class="mk-card-amount">' + n + ' lots<small>montant au dossier</small></span>';
    return '<span class="mk-card-amount" style="font-weight:600;color:var(--muted)">Selon dossier</span>';
  };

  // Carte marché conviviale (utilisée par dashboard, marchés, recherche, autorité)
  window._followedMarketIds = window._followedMarketIds || new Set();
  window.marketCard = function (m) {
    var isCom = m && m.kind === 'communique';
    var title = window.cleanVal(m.title, isCom ? 'Communiqué officiel' : 'Avis de marché public');
    var auth = window.cleanVal(m.authority, isCom ? 'DGCMEF / Autorité publique' : 'Autorité contractante');
    var mTok = m.tok || '';
    var href = mTok ? ('/fiche?t=' + encodeURIComponent(mTok)) : '/marches';
    var safeId = ('' + mTok).replace(/"/g, '&quot;');
    var isF = !isCom && mTok && window._followedMarketIds.has(mTok);
    var typeBadge = '<span class="mk-type ' + window.typeCls(m.type, m.communique_type) + '"><i data-icon="' + (isCom ? 'megaphone' : 'tag') + '" data-size="11"></i> ' + window.cleanVal(m.typeLabel, isCom ? 'Communiqué' : 'Avis') + '</span>';
    var rightTop = isCom
      ? '<span class="mk-type" style="font-size:10.5px">' + window.cleanVal(m.bulletin, 'Bulletin') + '</span>'
      : '<button type="button" class="mk-follow-btn' + (isF ? ' is-following' : '') + '" data-follow-id="' + safeId + '" title="' + (isF ? 'Marché suivi' : 'Suivre ce marché') + '" aria-label="Suivre ce marché">'
      + '<i data-icon="' + (isF ? 'check' : 'bookmark') + '" data-size="13"></i>'
      + '<span>' + (isF ? 'Suivi' : 'Suivre') + '</span>'
      + '</button>';
    var bottomHtml;
    if (isCom) {
      var comLeft = m.deadline
        ? window.deadlinePill(m)
        : '<span class="deadline-pill neutral" title="' + window.cleanVal(m.motif, m.typeLabel).replace(/"/g, '&quot;') + '"><i data-icon="file-text" data-size="13"></i> ' + window.cleanVal(m.motif, m.pub_raw || window.fmtDate(m.pub) || 'Communiqué officiel') + '</span>';
      var comRight = '<span class="mk-card-amount" style="font-weight:600;font-size:11.5px;color:var(--muted);max-width:45%;overflow:hidden;text-overflow:ellipsis">' + (m.ref && m.ref !== 'N/A' ? m.ref : window.cleanVal(m.pub_raw, window.fmtDate(m.pub))) + '</span>';
      bottomHtml = comLeft + comRight;
    } else {
      bottomHtml = window.deadlinePill(m) + window.marketAmount(m);
    }
    return '<a class="mk-card" href="' + href + '" target="_blank" rel="noopener noreferrer">'
      + '<div class="mk-card-top">'
      + '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0">'
      + typeBadge
      + window.sectorChip(m.sector)
      + '</div>'
      + rightTop
      + '</div>'
      + '<div class="mk-card-title">' + title + '</div>'
      + '<div class="mk-card-auth"><i data-icon="landmark" data-size="13"></i><span>' + auth + '</span></div>'
      + '<div class="mk-card-bottom">' + bottomHtml + '</div>'
      + '</a>';
  };

  window.syncCardFollowButtons = function () {
    document.querySelectorAll('.mk-follow-btn[data-follow-id]').forEach(function (btn) {
      var id = btn.getAttribute('data-follow-id');
      var isF = window._followedMarketIds.has(id);
      btn.classList.toggle('is-following', isF);
      btn.title = isF ? 'Marché suivi' : 'Suivre ce marché';
      btn.innerHTML = '<i data-icon="' + (isF ? 'check' : 'bookmark') + '" data-size="13"></i><span>' + (isF ? 'Suivi' : 'Suivre') + '</span>';
      if (window.renderIcons) window.renderIcons(btn);
    });
  };

  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('.mk-follow-btn') : null;
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    var id = btn.getAttribute('data-follow-id');
    if (!id || !window.VBF) return;
    window.VBF.me().then(function (u) {
      if (!u) {
        location.href = '/connexion?next=' + encodeURIComponent(location.pathname + location.search);
        return;
      }
      var isF = window._followedMarketIds.has(id);
      var req = isF
        ? window.VBF.api('/api/suivis/' + encodeURIComponent(id), { method: 'DELETE' })
        : window.VBF.api('/api/suivis', { body: { tok: id } });
      req.then(function () {
        if (isF) window._followedMarketIds.delete(id);
        else window._followedMarketIds.add(id);
        window.syncCardFollowButtons();
        if (window.toast) window.toast(isF ? 'Retiré de vos suivis' : 'Marché suivi ✓');
      });
    });
  }, true);

  if (window.VBF) {
    window.VBF.api('/api/suivis/ids').then(function (ids) {
      if (Array.isArray(ids)) {
        window._followedMarketIds = new Set(ids);
        window.syncCardFollowButtons();
      }
    }).catch(function () { });
  } else {
    document.addEventListener('DOMContentLoaded', function () {
      if (window.VBF) {
        window.VBF.api('/api/suivis/ids').then(function (ids) {
          if (Array.isArray(ids)) {
            window._followedMarketIds = new Set(ids);
            window.syncCardFollowButtons();
          }
        }).catch(function () { });
      }
    });
  }

  // Modale universelle : Signaler un problème sur un avis ou un résultat
  window.openReportModal = function (opts) {
    opts = opts || {};
    var old = document.getElementById('vbf-report-modal');
    if (old) old.remove();

    var wrap = document.createElement('div');
    wrap.id = 'vbf-report-modal';
    wrap.style.cssText = 'position:fixed;inset:0;background:rgba(15,23,42,.55);backdrop-filter:blur(3px);z-index:9999;display:flex;align-items:center;justify-content:center;padding:16px';
    wrap.innerHTML =
      '<div style="background:var(--surface,#fff);color:var(--ink,#0f172a);border:1px solid var(--line,#e2e8f0);border-radius:16px;max-width:460px;width:100%;padding:22px;box-shadow:0 20px 45px rgba(0,0,0,.22)">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">'
      + '<h3 style="margin:0;font-size:16px;font-weight:800;display:flex;align-items:center;gap:8px"><i data-icon="flag" data-size="16" style="color:#d97706"></i> Signaler un problème</h3>'
      + '<button type="button" id="rep-close" style="background:none;border:none;font-size:20px;cursor:pointer;color:var(--muted)">&times;</button>'
      + '</div>'
      + '<p style="font-size:12.5px;color:var(--muted);margin:0 0 12px">Signalez une erreur (budget, lots, date, PDF manquant…) sur : <strong>' + (opts.title || opts.id || 'cet élément') + '</strong></p>'
      + '<label style="display:block;font-size:12px;font-weight:700;margin-bottom:5px">Type de problème</label>'
      + '<select id="rep-motif" style="width:100%;padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:var(--bg,#fff);color:var(--ink);font-size:13px;margin-bottom:10px">'
      + '<option value="Budget ou montant incorrect">Budget ou montant incorrect</option>'
      + '<option value="Lots manquants ou incomplets">Lots manquants ou incomplets</option>'
      + '<option value="Date limite ou clôture erronée">Date limite ou clôture erronée</option>'
      + '<option value="Caution ou coût DAO erroné">Caution ou coût DAO erroné</option>'
      + '<option value="Autre anomalie">Autre anomalie</option>'
      + '</select>'
      + '<label style="display:block;font-size:12px;font-weight:700;margin-bottom:5px">Détails constatés *</label>'
      + '<textarea id="rep-msg" rows="3" placeholder="Ex : Le budget réel indiqué dans le PDF est de..." style="width:100%;padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:var(--bg,#fff);color:var(--ink);font-size:13px;margin-bottom:10px;resize:vertical"></textarea>'
      + '<label style="display:block;font-size:12px;font-weight:700;margin-bottom:5px">Votre email / téléphone (optionnel)</label>'
      + '<input id="rep-contact" placeholder="Pour être informé de la correction" style="width:100%;padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:var(--bg,#fff);color:var(--ink);font-size:13px;margin-bottom:14px">'
      + '<div style="display:flex;justify-content:flex-end;gap:8px">'
      + '<button type="button" class="button secondary-button" id="rep-cancel">Annuler</button>'
      + '<button type="button" class="button" id="rep-send"><i data-icon="send" data-size="14"></i> Envoyer le signalement</button>'
      + '</div></div>';
    document.body.appendChild(wrap);
    if (window.renderIcons) window.renderIcons(wrap);

    function close() { wrap.remove(); }
    document.getElementById('rep-close').addEventListener('click', close);
    document.getElementById('rep-cancel').addEventListener('click', close);
    wrap.addEventListener('click', function (e) { if (e.target === wrap) close(); });

    document.getElementById('rep-send').addEventListener('click', function () {
      var motif = document.getElementById('rep-motif').value;
      var msg = document.getElementById('rep-msg').value.trim();
      var contact = document.getElementById('rep-contact').value.trim();
      if (msg.length < 4) {
        if (window.toast) window.toast('Veuillez décrire le problème (min 4 caractères)');
        return;
      }
      fetch('/api/support/report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          type_cible: opts.type || 'avis',
          cible_id: String(opts.id || ''),
          cible_titre: String(opts.title || ''),
          motif: motif,
          message: msg,
          contact: contact || null
        })
      }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        close();
        if (window.toast) window.toast('Signalement envoyé à l’administrateur ✓');
      }).catch(function () {
        if (window.toast) window.toast('Erreur lors de l’envoi du signalement');
      });
    });
  };

  // Tuile de secteur (grille d'exploration)
  window.sectorTile = function (name, count) {
    var s = window.sectorMeta(name);
    return '<a class="sector-tile" style="--sec:' + s.col + '" href="/marches?sector=' + encodeURIComponent(name) + '">'
      + '<div class="sec-ico"><i data-icon="' + s.icon + '" data-size="20"></i></div>'
      + '<div class="sec-body"><span class="sec-name" title="' + name + '">' + name + '</span><span class="sec-count"><b>' + count + '</b> marché' + (count > 1 ? 's' : '') + '</span></div></a>';
  };

  // ============================================================
  // RECHERCHE ET RENDU DE MARCHÉS SIMILAIRES NON CLÔTURÉS
  // ============================================================
  window.findSimilarOpenMarkets = function (target, limit) {
    limit = limit || 4;
    if (!target) return [];
    var all = (window.DATA && window.DATA.markets) || [];
    if (!all.length) return [];

    var STOPWORDS = {
      'de': 1, 'des': 1, 'du': 1, 'la': 1, 'le': 1, 'les': 1, 'au': 1, 'aux': 1, 'et': 1, 'en': 1, 'un': 1, 'une': 1,
      'pour': 1, 'par': 1, 'dans': 1, 'sur': 1, 'avec': 1, 'sans': 1, 'sous': 1, 'vers': 1, 'chez': 1, 'd': 1, 'l': 1, 'a': 1,
      'profit': 1, 'fourniture': 1, 'acquisition': 1, 'travaux': 1, 'projet': 1, 'marche': 1, 'realisation': 1,
      'construction': 1, 'services': 1, 'recrutement': 1, 'avis': 1, 'appel': 1, 'offres': 1, 'dossier': 1, 'burkina': 1, 'faso': 1
    };

    function extractTokens(str) {
      if (!str) return [];
      var clean = ('' + str).toLowerCase().replace(/[^a-zàâäéèêëîïôöùûüç0-9\s]/g, ' ');
      var parts = clean.split(/\s+/);
      var res = [];
      for (var i = 0; i < parts.length; i++) {
        var w = parts[i];
        if (w.length >= 4 && !STOPWORDS[w]) res.push(w);
      }
      return res;
    }

    var targetId = target.id;
    var targetTitle = target.title || target.objet_marche || '';
    var targetKws = extractTokens(targetTitle);
    var targetSec = target.sector || target.secteur_activite || '';
    var targetCat = target.category || target.categorie_marche || '';
    var targetAuth = target.authority || target.autorite_contractante || '';

    var candidates = [];
    for (var i = 0; i < all.length; i++) {
      var m = all[i];
      if (m.id === targetId) continue;
      if (m.status !== 'open' && (m.type === 'RP' || m.type === 'result')) continue;

      // Vérification que la date de clôture n'est pas passée
      var dLeft = window.daysLeft(m);
      if (dLeft < 0) continue; // Déjà clôturé

      var score = 0;
      var reasons = [];

      if (targetSec && m.sector && m.sector === targetSec) {
        score += 40;
        reasons.push(m.sector);
      }
      if (targetCat && m.category && m.category === targetCat) {
        score += 15;
      }
      if (targetAuth && m.authority && m.authority === targetAuth) {
        score += 15;
        reasons.push('Même acheteur');
      }

      var mKws = extractTokens(m.title || '');
      var shared = [];
      for (var j = 0; j < targetKws.length; j++) {
        var kw = targetKws[j];
        if (mKws.indexOf(kw) > -1 && shared.indexOf(kw) === -1) {
          shared.push(kw);
          score += 25;
        }
      }
      if (shared.length > 0) {
        reasons.push(shared.slice(0, 2).join(', '));
      }

      if (score >= 35) {
        candidates.push({
          market: m,
          score: Math.min(score, 100),
          reasons: reasons,
          daysLeft: dLeft
        });
      }
    }

    candidates.sort(function (a, b) {
      if (b.score !== a.score) return b.score - a.score;
      return a.daysLeft - b.daysLeft;
    });

    return candidates.slice(0, limit);
  };

  window.renderSimilarOpenMarkets = function (target, host) {
    if (!host || !target) return;

    // Essai via API d'abord si disponible, sinon fallback immédiat synchrone
    function renderList(items) {
      if (!items || !items.length) {
        host.innerHTML = '';
        return;
      }

      var cardsHtml = items.map(function (item) {
        var raw = item.market || item;
        var m = raw.title ? raw : {
          id: raw.id,
          title: raw.objet_marche || 'Avis de marché public',
          authority: raw.autorite_contractante || 'Autorité contractante',
          amount: raw.budget_previsionnel_fcfa || 0,
          deadline: item.deadline_iso || raw.date_limite_depot || '',
          deadline_raw: raw.date_limite_depot || '',
          sector: raw.secteur_activite || 'Services Généraux & Divers',
          type: (raw.type_procedure || '').toLowerCase().indexOf('prix') > -1 ? 'DP' : 'AO',
          typeLabel: raw.type_procedure || 'Avis',
          ref: raw.reference_dossier || '',
          bulletin: raw.numero_bulletin || ''
        };
        var score = item.score || item.similarity_score || 85;
        var reasonsText = (item.reasons && item.reasons.length) ? item.reasons.slice(0, 2).join(' · ') : (m.sector || 'Secteur identique');

        return '<div class="sim-card-wrapper" style="display:flex;flex-direction:column;gap:6px">'
          + '<div class="sim-pill-badge" style="align-self:flex-start;background:linear-gradient(135deg, #0d5c46, #004331);color:#aaf1d4;font-size:10.5px;font-weight:700;padding:3px 10px;border-radius:999px;box-shadow:0 2px 6px rgba(0,0,0,0.14);display:inline-flex;align-items:center;gap:5px;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">'
          + '<i data-icon="sparkles" data-size="11"></i> ' + score + '% match · ' + reasonsText + '</div>'
          + window.marketCard(m)
          + '</div>';
      }).join('');

      host.innerHTML =
        '<section class="panel similar-markets-panel" style="margin-top:24px;border:1px solid #8cd2b6;border-left:5px solid #004331;border-radius:14px;padding:20px;background:var(--surface,#fff);box-shadow:0 4px 16px rgba(13,92,70,0.06)">'
        + '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px">'
        + '<div>'
        + '<h2 style="display:flex;align-items:center;gap:8px;font-size:17px;font-weight:700;color:#004331;margin:0">'
        + '<i data-icon="radar" data-size="18" style="color:#904d00"></i> Marchés similaires encore ouverts (Clôture à venir)'
        + '</h2>'
        + '<p style="font-size:13px;color:#555;margin:4px 0 0">'
        + 'Opportunités équivalentes détectées par le radar dont la date limite de soumission n\'est pas encore échue.'
        + '</p>'
        + '</div>'
        + '<a href="/marches?search=' + encodeURIComponent(target.sector || (target.title || '').split(' ')[0] || '') + '" class="button secondary-button" style="font-size:12px;padding:6px 14px;border-radius:999px;display:inline-flex;align-items:center;gap:6px">'
        + '<i data-icon="search" data-size="12"></i> Explorer tout le secteur</a>'
        + '</div>'
        + '<div class="mk-grid" style="margin-top:14px">' + cardsHtml + '</div>'
        + '</section>';

      if (window.renderIcons) window.renderIcons(host);
    }

    // Appel API authentifié avec token opaque (zéro ID séquentiel)
    if (target.tok) {
      fetch('/api/markets/' + encodeURIComponent(target.tok) + '/similar-open?limit=4', { credentials: 'include' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (data && data.results && data.results.length) {
            renderList(data.results);
          } else {
            renderList(window.findSimilarOpenMarkets(target, 4));
          }
        })
        .catch(function () {
          renderList(window.findSimilarOpenMarkets(target, 4));
        });
    } else {
      renderList(window.findSimilarOpenMarkets(target, 4));
    }
  };

  // ============================================================
  // SEUILS RÉGLEMENTAIRES DGCMEF (EXACTS OU PRÉDICTIFS) & TRI RANG
  // ============================================================
  window.parseRankNumber = function (sm) {
    if (!sm) return 9999;
    if (sm.rang_numerique != null && Number(sm.rang_numerique) > 0) return Number(sm.rang_numerique);
    var cls = (sm.classement || '').toString().trim().toLowerCase();
    var m = cls.match(/^(\d+)/);
    if (m && Number(m[1]) > 0) return Number(m[1]);
    if (sm.est_attributaire) return 1;
    return 9999;
  };

  window.sortSoumissionnaires = function (soums) {
    return (soums || []).slice().sort(function (a, b) {
      var ra = window.parseRankNumber(a);
      var rb = window.parseRankNumber(b);
      if (ra !== rb) return ra - rb;
      var wa = a.est_attributaire ? 0 : 1;
      var wb = b.est_attributaire ? 0 : 1;
      if (wa !== wb) return wa - wb;
      var ta = Number(a.score_technique || 0);
      var tb = Number(b.score_technique || 0);
      if (ta !== tb) return tb - ta;
      return (a.id || 0) - (b.id || 0);
    });
  };

  window.formatOfferAmounts = function (sm) {
    var f = window.fmtAmount;
    function fmtRange(vmin, vmax) {
      if (!vmin && !vmax) return null;
      if (vmin && vmax && Number(vmin) !== Number(vmax)) return f(vmin) + ' – ' + f(vmax);
      return f(vmax || vmin);
    }
    var corTTC = fmtRange(sm.montant_corrige_ttc_min, sm.montant_corrige_ttc_max);
    var luTTC = fmtRange(sm.montant_lu_ttc_min, sm.montant_lu_ttc_max);
    var corHT = fmtRange(sm.montant_corrige_htva_min, sm.montant_corrige_htva_max);
    var luHT = fmtRange(sm.montant_lu_htva_min, sm.montant_lu_htva_max);

    var lines = [];
    if (corTTC) lines.push('<div><strong>' + corTTC + '</strong> <small style="color:var(--primary);font-weight:700">Corrigé TTC</small></div>');
    if (luTTC && luTTC !== corTTC) lines.push('<div style="font-size:11.5px;color:var(--muted)">Lu TTC : ' + luTTC + '</div>');
    if (corHT) lines.push('<div style="' + (corTTC ? 'font-size:11.5px;color:var(--muted)' : 'font-weight:700') + '">' + (corTTC ? 'Corrigé HTVA : ' : '') + corHT + (!corTTC ? ' <small style="color:var(--primary);font-weight:700">Corrigé HTVA</small>' : '') + '</div>');
    if (luHT && luHT !== corHT) lines.push('<div style="' + ((corTTC || corHT) ? 'font-size:11.5px;color:var(--muted)' : 'font-weight:700') + '">' + ((corTTC || corHT) ? 'Lu HTVA : ' : '') + luHT + ((!corTTC && !corHT) ? ' <small style="color:var(--muted);font-weight:600">Lu HTVA</small>' : '') + '</div>');
    if (!lines.length && luTTC) lines.push('<div><strong>' + luTTC + '</strong> <small>Lu TTC</small></div>');
    return lines.length ? lines.join('') : '—';
  };

  window.renderPodiumHtml = function (soums, infructueux) {
    if (!soums || !soums.length) return '';
    var sorted = window.sortSoumissionnaires(soums);
    var t1 = [], t2 = [], t3 = [];
    sorted.forEach(function (sm) {
      var r = window.parseRankNumber(sm);
      if (r === 1) t1.push(sm);
      else if (r === 2) t2.push(sm);
      else if (r === 3) t3.push(sm);
    });
    if (!t1.length && !t2.length && !t3.length) return '';
    if (t1.length > 5) {
      return '<div style="padding:10px 14px;border-radius:10px;background:var(--primary-light);color:var(--primary);font-size:12.5px;font-weight:700;margin-bottom:12px;display:flex;align-items:center;gap:8px">'
        + '<i data-icon="users" data-size="15"></i> Constitution de répertoire / agrément : ' + t1.length + ' entreprises retenues (voir le tableau ci-dessous)'
        + '</div>';
    }

    function tierCard(rank, label, cls, items) {
      var body = items.length ? items.map(function (sm) {
        var nm = sm.nom_soumissionnaire || '—';
        var amt = window.formatOfferAmounts(sm);
        var scoreHtml = sm.score_technique != null ? ('<span class="res-podium-sub">Note tech. : ' + sm.score_technique + ' pts</span>') : '';
        var link = sm.ent_tok
          ? '<a href="/entreprises?t=' + encodeURIComponent(sm.ent_tok) + '" style="color:inherit;text-decoration:underline;text-decoration-color:rgba(0,0,0,.2)">' + nm + '</a>'
          : nm;
        return '<div class="res-podium-entry">' + link + (scoreHtml ? '<br>' + scoreHtml : '') + (amt !== '—' ? '<div class="res-podium-sub" style="margin-top:2px">' + amt.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim() + '</div>' : '') + '</div>';
      }).join('<hr style="border:none;border-top:1px solid rgba(0,0,0,.08);margin:4px 0">') : '<div class="res-podium-sub" style="opacity:.6">Non attribué / néant</div>';

      return '<div class="res-podium-card ' + cls + '">'
        + '<span class="res-podium-badge"><i data-icon="' + (rank === 1 ? 'trophy' : 'award') + '" data-size="11"></i> ' + label + '</span>'
        + '<div class="res-podium-names">' + body + '</div>'
        + '</div>';
    }

    var lbl1 = infructueux ? '1er classé' : '1er · Attributaire';
    return '<div class="res-podium">'
      + tierCard(1, lbl1 + (t1.length > 1 ? 's (' + t1.length + ')' : ''), 'rank-1', t1)
      + tierCard(2, '2ème' + (t2.length > 1 ? 's (' + t2.length + ')' : ''), 'rank-2', t2)
      + tierCard(3, '3ème' + (t3.length > 1 ? 's (' + t3.length + ')' : ''), 'rank-3', t3)
      + '</div>';
  };

  window.renderThresholdBox = function (budgetE, exact) {
    var f = window.fmtAmount;
    exact = exact || {};
    var hasExact = !!(exact.borne_inf || exact.seuil_tol || exact.moyenne_offres || exact.borne_sup);
    var eVal = Number(exact.budget_prev || budgetE || 0);

    if (hasExact) {
      var mVal = Number(exact.moyenne_offres || 0);
      var bInf = Number(exact.borne_inf || 0);
      var tol5 = Number(exact.seuil_tol || (bInf ? Math.round(bInf * 0.95) : 0));
      var bSup = Number(exact.borne_sup || 0);

      return '<div class="thresh-card">'
        + '<div class="thresh-head"><h4><i data-icon="calculator" data-size="15" style="color:var(--primary)"></i> Seuils d’évaluation &amp; tolérance 5%</h4><span class="thresh-tag">Valeurs officielles PV</span></div>'
        + '<div class="thresh-grid">'
        + (eVal ? '<div class="thresh-cell"><span>Budget prévu (E)</span><b>' + f(eVal) + '</b><small>Enveloppe prévisionnelle</small></div>' : '')
        + (mVal ? '<div class="thresh-cell"><span>Moyenne pondérée (M)</span><b>' + f(mVal) + '</b><small>M = 0,5·P + 0,5·E</small></div>' : '')
        + (bInf ? '<div class="thresh-cell highlight"><span>Borne inf. (0,85 M)</span><b>' + f(bInf) + '</b><small>Seuil offre basse</small></div>' : '')
        + (tol5 ? '<div class="thresh-cell warn"><span>Seuil tolérance 5%</span><b>' + f(tol5) + '</b><small>0,85 M × 0,95 (-5%)</small></div>' : '')
        + (bSup ? '<div class="thresh-cell"><span>Borne sup. (1,15 M)</span><b>' + f(bSup) + '</b><small>Plafond anomalie haute</small></div>' : '')
        + '</div>'
        + '<p class="thresh-formula">Règle DGCMEF : M = 0,5 × Moyenne des offres conformes (P) + 0,5 × Budget prévu (E). Toute offre inférieure à 0,85·M avec tolérance de 5% (0,85·M × 0,95) est évaluée comme anormalement basse.</p>'
        + '</div>';
    }

    var canSeeAmounts = !(opts && opts.locked === true);
    if (eVal && eVal > 0 && canSeeAmounts) {
      var estM = Math.round(eVal * 0.934);
      var estBinf = Math.round(eVal * 0.795);
      var estTol = Math.round(estBinf * 0.95);
      var estBsup = Math.round(estM * 1.15);
      var minTol = Math.round(eVal * 0.74);
      var maxTol = Math.round(eVal * 0.80);

      return '<div class="thresh-card predictive">'
        + '<div class="thresh-head"><h4><i data-icon="sparkles" data-size="15" style="color:var(--accent)"></i> Estimation prédictive du seuil DGCMEF</h4><span class="thresh-tag">Projection indicative</span></div>'
        + '<div class="thresh-grid">'
        + '<div class="thresh-cell"><span>Budget prévisionnel (E)</span><b>' + f(eVal) + '</b><small>Donnée de référence DAO</small></div>'
        + '<div class="thresh-cell highlight"><span>Borne inf. estimée</span><b>~' + f(estBinf) + '</b><small>≈ 79,5% de E (0,85 M)</small></div>'
        + '<div class="thresh-cell warn"><span>Plancher tolérance 5%</span><b>~' + f(estTol) + '</b><small>Fourchette : ' + f(minTol) + ' – ' + f(maxTol) + '</small></div>'
        + '<div class="thresh-cell"><span>Borne sup. estimée</span><b>~' + f(estBsup) + '</b><small>Plafond (1,15 M)</small></div>'
        + '</div>'
        + '<p class="thresh-formula"><b>Avertissement :</b> Calcul prédictif basé sur M = 0,5·P + 0,5·E, Borne inf. = 0,85·M et Tolérance 5% = 0,95 × Borne inf., avec une médiane historique nationale P/E ≈ 87% (M ≈ 93,4% de E). Le seuil officiel réel dépendra des offres déposées par vos concurrents.</p>'
        + '</div>';
    }

    return '';
  };
})();
