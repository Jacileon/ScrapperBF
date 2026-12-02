// Shell applicatif officiel : sidebar, topbar, navigation, thème et recherche Ctrl+K
(function(){
  var D = window.DATA || { user: { initials: 'BF', name: 'DGCMEF', role: 'Direction Générale' }, markets: [] };
  var page = (document.getElementById('app')||{}).dataset ? document.getElementById('app').dataset.page : '';
  
  var NAV = [
    {href:'/tableau-de-bord', key:'dashboard', icon:'house', label:'Tableau de bord'},
    {href:'/marches', key:'markets', icon:'briefcase-business', label:'Marchés publics'},
    {href:'/mes-marches', key:'suivis', icon:'bookmark', label:'Mes marchés'},
    {href:'/resultats', key:'resultats', icon:'trophy', label:'Résultats', feature:'resultats'},
    {href:'/entreprises', key:'entreprises', icon:'building2', label:'Entreprises', feature:'entreprises'},
    {href:'/radar', key:'radar', icon:'radar', label:'Radar concurrent'},
    {href:'/autorites', key:'authorities', icon:'landmark', label:'Autorités'},
    {href:'/espace', key:'profil', icon:'user', label:'Mon espace'}
  ];

  var MOBILE = [
    {href:'/tableau-de-bord', key:'dashboard', icon:'house', label:'Tableau'},
    {href:'/marches', key:'markets', icon:'briefcase-business', label:'Marchés'},
    {href:'/resultats', key:'resultats', icon:'trophy', label:'Résultats'},
    {href:'/entreprises', key:'entreprises', icon:'building2', label:'Entreprises'}
  ];

  function el(html){ var t=document.createElement('template'); t.innerHTML=html.trim(); return t.content.firstChild; }

  var navHtml = NAV.map(function(n){
    var active = n.key===page ? ' active':'';
    return '<a class="nav-link'+active+'" href="'+n.href+'"'+(active?' aria-current="page"':'')+'><i data-icon="'+n.icon+'" data-size="18"></i><span>'+n.label+'</span></a>';
  }).join('');

  var sidebar = el(
    '<aside class="sidebar" id="app-sidebar" aria-label="Menu">'
    +'<a class="sidebar-brand" href="/tableau-de-bord"><img class="sidebar-brand-logo" src="/assets/logo.svg" alt=""><div class="sidebar-brand-text"><strong>VEILLE BF</strong><span>Marchés publics · Burkina Faso</span></div></a>'
    +'<nav class="sidebar-nav">'+navHtml+'</nav>'
    +'<div class="sidebar-db-status" style="margin:14px 12px;padding:12px 14px;background:var(--primary-light);border:1px solid var(--line,#e2e8f0);border-radius:10px;font-size:12px">'
    +'<div id="vbf-sb-fresh" style="font-weight:700;color:var(--primary);display:flex;align-items:center;gap:6px"><i data-icon="sparkles" data-size="14"></i> Flux DGCMEF en direct</div>'
    +'<div id="vbf-sb-counts" style="margin-top:4px;color:var(--muted)">Synchronisation…</div>'
    +'<div id="vbf-sb-amount" style="margin-top:2px;font-weight:700;color:var(--ink)">—</div>'
    +'</div>'
    +'<div style="padding:0 12px 6px"><a class="button secondary-button" href="/accueil" style="width:100%;justify-content:center;gap:8px;font-size:12px;padding:7px 12px"><i data-icon="globe" data-size="14"></i> Page d’accueil publique</a></div>'
    +'<div style="padding:0 12px 10px"><a class="button secondary-button" href="/espace#support" style="width:100%;justify-content:center;gap:8px;font-size:12.5px;padding:9px 12px"><i data-icon="life-buoy" data-size="15"></i> Contact Support</a></div>'
    +'<div class="sidebar-footer"><div class="sidebar-footer-brand"><img class="mini-logo" src="/assets/logo.svg" alt=""><div><strong style="display:block;font-size:12px;color:var(--ink)">DGCMEF · BF</strong><span style="font-size:10px">Base officielle temps réel</span></div></div>'
    +'</div>'
    +'</aside>'
  );

  var topbar = el(
    '<header class="topbar">'
    +'<div class="topbar-left">'
    +'<button class="menu-toggle" aria-label="Ouvrir le menu" type="button"><i data-icon="menu" data-size="22"></i></button>'
    +'<button class="kbar-trigger" type="button" id="kbar-open"><i data-icon="search" data-size="16"></i> Rechercher un marché, une autorité… <kbd>Ctrl K</kbd></button>'
    +'</div>'
    +'<button class="icon-btn" id="theme-toggle" title="Changer de thème" type="button"><i data-icon="moon" data-size="19"></i></button>'
    +'<div class="notif-wrap" id="notif-wrap" hidden>'
    +'<button class="icon-btn" id="notif-bell" title="Notifications" type="button"><i data-icon="bell" data-size="19"></i><span class="notif-badge" id="notif-badge" hidden>0</span></button>'
    +'<div class="notif-panel" id="notif-panel" hidden></div>'
    +'</div>'
    +'<div id="user-slot"></div>'
    +'</header>'
  );

  var overlay = el('<div class="sidebar-overlay" aria-hidden="true"></div>');

  var mobileNav = el('<nav class="mobile-bottom-nav" aria-label="Navigation mobile">'
    + MOBILE.map(function(n){ var a=n.key===page?' active':''; return '<a class="'+a+'" href="'+n.href+'"'+(a?' aria-current="page"':'')+'><i data-icon="'+n.icon+'" data-size="20"></i><span>'+n.label+'</span></a>'; }).join('')
    + '</nav>');

  var main = document.querySelector('main.main') || document.querySelector('main');
  var shell = el('<div class="shell"></div>');
  main.parentNode.insertBefore(shell, main);
  shell.appendChild(sidebar); shell.appendChild(topbar); shell.appendChild(main);
  document.body.appendChild(overlay); document.body.appendChild(mobileNav);

  // ---- Thème sombre / clair ----
  try{
    var saved=localStorage.getItem('veillebf-theme');
    if(saved==='dark'){
      document.documentElement.setAttribute('data-theme','dark');
      document.documentElement.classList.add('dark');
    } else if(saved==='light'){
      document.documentElement.setAttribute('data-theme','light');
      document.documentElement.classList.remove('dark');
    }
  }catch(e){}

  function syncThemeIcon(){
    var isDark = document.documentElement.getAttribute('data-theme')==='dark' || document.documentElement.classList.contains('dark');
    var b = document.getElementById('theme-toggle');
    if(b){
      b.innerHTML = '';
      b.setAttribute('title', isDark ? 'Basculer en Mode Jour (Clair)' : 'Basculer en Mode Sombre (Nuit)');
      var i = document.createElement('i');
      i.setAttribute('data-icon', isDark ? 'sun' : 'moon');
      i.setAttribute('data-size', '19');
      b.appendChild(i);
      window.renderIcons(b);
    }
  }

  window.toggleTheme = function(){
    var isDark = document.documentElement.getAttribute('data-theme')==='dark' || document.documentElement.classList.contains('dark');
    var next = isDark ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    if(next === 'dark'){
      document.documentElement.classList.add('dark');
    } else {
      document.documentElement.classList.remove('dark');
    }
    try{ localStorage.setItem('veillebf-theme', next); }catch(e){}
    syncThemeIcon();
    if(window.toast) window.toast(next === 'dark' ? 'Mode Sombre activé 🌙' : 'Mode Jour activé ☀️');
  };

  window.renderIcons();
  syncThemeIcon();

  var themeBtn = document.getElementById('theme-toggle');
  if(themeBtn){
    themeBtn.addEventListener('click', window.toggleTheme);
  }

  // ---- Menu mobile ----
  function closeSidebar(){ sidebar.classList.remove('open'); overlay.classList.remove('open'); }
  document.querySelector('.menu-toggle').addEventListener('click',function(){ sidebar.classList.toggle('open'); overlay.classList.toggle('open'); });
  overlay.addEventListener('click', closeSidebar);

  // ---- Toast notifications ----
  var toastEl;
  window.toast=function(msg){ if(!toastEl){ toastEl=el('<div class="toast"></div>'); document.body.appendChild(toastEl); } toastEl.textContent=msg; toastEl.classList.add('show'); clearTimeout(toastEl._t); toastEl._t=setTimeout(function(){ toastEl.classList.remove('show'); },2200); };

  // ---- Palette de commandes (Ctrl + K) ----
  var kb = el(
    '<div class="kbar-overlay" id="kbar"><div class="kbar">'
    +'<div class="kbar-input"><i data-icon="search" data-size="18"></i><input id="kbar-q" placeholder="Rechercher par objet, autorité, référence…" autocomplete="off"></div>'
    +'<div class="kbar-results" id="kbar-res"></div>'
    +'<div class="kbar-hint"><span>↑↓ naviguer</span><span>↵ ouvrir</span><span>Échap fermer</span></div>'
    +'</div></div>'
  );
  document.body.appendChild(kb);
  window.renderIcons(kb);
  var qEl=kb.querySelector('#kbar-q'), resEl=kb.querySelector('#kbar-res'), sel=0, items=[];

  function buildItems(q){
    var D = window.DATA || {};
    q=(q||'').toLowerCase().trim();
    var out=[];
    NAV.forEach(function(n){
      if(!q||n.label.toLowerCase().indexOf(q)>-1) out.push({href:n.href,title:n.label,sub:'Page de navigation',icon:n.icon||'file-text'});
    });
    ((window.DATA && window.DATA.markets) || []).forEach(function(m){
      if(!q || (m.title||'').toLowerCase().indexOf(q)>-1 || (m.authority||'').toLowerCase().indexOf(q)>-1 || String(m.ref||'').toLowerCase().indexOf(q)>-1)
        out.push({href: m.tok ? ('/fiche?t='+encodeURIComponent(m.tok)) : '/marches',title:m.title,sub:m.authority+' · '+m.typeLabel,icon:'file-text'});
    });
    return out.slice(0,12);
  }
  function renderKbar(){
    items=buildItems(qEl.value); sel=0;
    if(!items.length){ resEl.innerHTML='<div class="kbar-empty">Aucun résultat trouvé.</div>'; return; }
    resEl.innerHTML=items.map(function(it,i){ return '<a class="kbar-item'+(i===0?' sel':'')+'" href="'+it.href+'"><i data-icon="'+it.icon+'" data-size="16"></i><div><div>'+it.title.slice(0,75)+'</div><div class="ki-sub">'+it.sub+'</div></div></a>'; }).join('');
    window.renderIcons(resEl);
  }
  function openKbar(){ kb.classList.add('open'); qEl.value=''; renderKbar(); if(!window.DATA && window.VBF_LIVE) window.VBF_LIVE.ready().then(renderKbar).catch(function(){}); setTimeout(function(){qEl.focus();},30); }
  function closeKbar(){ kb.classList.remove('open'); }
  function moveSel(d){ var links=resEl.querySelectorAll('.kbar-item'); if(!links.length) return; links[sel]&&links[sel].classList.remove('sel'); sel=(sel+d+links.length)%links.length; links[sel].classList.add('sel'); links[sel].scrollIntoView({block:'nearest'}); }

  var openBtn=document.getElementById('kbar-open'); if(openBtn) openBtn.addEventListener('click',openKbar);
  qEl.addEventListener('input',renderKbar);
  kb.addEventListener('click',function(e){ if(e.target===kb) closeKbar(); });
  document.addEventListener('keydown',function(e){
    if((e.ctrlKey||e.metaKey)&&(e.key==='k'||e.key==='K')){ e.preventDefault(); kb.classList.contains('open')?closeKbar():openKbar(); return; }
    if(!kb.classList.contains('open')) return;
    if(e.key==='Escape') closeKbar();
    else if(e.key==='ArrowDown'){ e.preventDefault(); moveSel(1); }
    else if(e.key==='ArrowUp'){ e.preventDefault(); moveSel(-1); }
    else if(e.key==='Enter'){ var links=resEl.querySelectorAll('.kbar-item'); if(links[sel]) location.href=links[sel].getAttribute('href'); }
  });

  window.renderIcons();

  // ---- Cloche de notifications (alerte résultat « boucle fermée ») ----
  var notifStyle = document.createElement('style');
  notifStyle.textContent =
    '.notif-wrap{position:relative}'
    +'#notif-bell{position:relative}'
    +'.notif-badge{position:absolute;top:-3px;right:-3px;min-width:16px;height:16px;padding:0 4px;border-radius:999px;background:var(--danger,#dc2626);color:#fff;font-size:10px;font-weight:700;line-height:16px;text-align:center}'
    +'.notif-panel{position:absolute;top:46px;right:0;width:340px;max-width:92vw;max-height:70vh;overflow-y:auto;background:var(--bg,#fff);border:1px solid var(--line,#e2e8f0);border-radius:14px;box-shadow:0 18px 44px rgba(0,0,0,.18);z-index:120;padding:6px}'
    +'.notif-head{font-weight:700;font-size:13px;padding:10px 12px 8px}'
    +'.notif-item{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border-radius:10px;color:var(--ink,#0f172a)}'
    +'.notif-item:hover{background:var(--primary-light)}'
    +'.notif-item.unread{background:var(--primary-light)}'
    +'.notif-item .ni-ico{width:30px;height:30px;border-radius:8px;flex-shrink:0;display:flex;align-items:center;justify-content:center;background:var(--primary-light);color:var(--primary)}'
    +'.notif-item .ni-title{font-weight:700;font-size:12.5px}'
    +'.notif-item .ni-msg{font-size:12px;color:var(--muted);margin-top:1px;line-height:1.35}'
    +'.notif-item .ni-time{font-size:10.5px;color:var(--muted);margin-top:3px}'
    +'.notif-empty{padding:26px 16px;text-align:center;color:var(--muted);font-size:13px;line-height:1.5}'
    +'.notif-all{display:block;text-align:center;font-size:12.5px;font-weight:700;color:var(--primary);padding:10px}';
  document.head.appendChild(notifStyle);

  function initNotifs(){
    var wrap=document.getElementById('notif-wrap'); if(!wrap) return;
    wrap.hidden=false;
    var bell=document.getElementById('notif-bell'),
        panel=document.getElementById('notif-panel'),
        badge=document.getElementById('notif-badge');
    function esc(s){ return (s==null?'':(''+s)).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];}); }
    function fmtDate(s){ if(!s) return ''; return (''+s).slice(0,16).replace('T',' '); }
    function render(d){
      var items=(d&&d.notifications)||[], unread=(d&&d.non_lus)||0;
      if(unread>0){ badge.textContent=unread>9?'9+':unread; badge.hidden=false; } else { badge.hidden=true; }
      if(!items.length){ panel.innerHTML='<div class="notif-empty">Aucune notification pour le moment.<br>Suivez des marchés pour être prévenu dès la publication des résultats.</div>'; return; }
      panel.innerHTML='<div class="notif-head">Notifications</div>'+items.map(function(n){
        var href=n.avis_tok?('/fiche?t='+encodeURIComponent(n.avis_tok)):'/mes-marches';
        return '<a class="notif-item'+(n.lu?'':' unread')+'" href="'+href+'">'
          +'<div class="ni-ico"><i data-icon="trophy" data-size="15"></i></div>'
          +'<div style="min-width:0"><div class="ni-title">'+esc(n.titre||'Résultat publié')+'</div>'
          +'<div class="ni-msg">'+esc(n.message||'')+'</div>'
          +'<div class="ni-time">'+esc(fmtDate(n.cree_le))+'</div></div></a>';
      }).join('')+'<a class="notif-all" href="/mes-marches">Voir mes marchés suivis</a>';
      window.renderIcons(panel);
    }
    function load(){ fetch('/api/notifications',{credentials:'include'}).then(function(r){return r.ok?r.json():null;}).then(function(d){ if(d) render(d); }).catch(function(){}); }
    bell.addEventListener('click', function(e){
      e.stopPropagation();
      var willOpen=panel.hidden;
      panel.hidden=!willOpen;
      if(willOpen && !badge.hidden){
        fetch('/api/notifications/read',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:'{}'})
          .then(function(){ badge.hidden=true; panel.querySelectorAll('.notif-item.unread').forEach(function(x){ x.classList.remove('unread'); }); }).catch(function(){});
      }
    });
    document.addEventListener('click', function(e){ if(!wrap.contains(e.target)) panel.hidden=true; });
    load();
  }

  // ---- Session : utilisateur réel, offre, déconnexion, verrouillage ----
  var FEAT_PLAN = {}; // features du plan courant

  function initials(name){
    name = (name||'').trim();
    if(!name) return 'VB';
    var parts = name.split(/\s+/);
    return (parts[0][0] + (parts[1] ? parts[1][0] : '')).toUpperCase();
  }

  function renderAnon(){
    var slot = document.getElementById('user-slot');
    if(!slot) return;
    slot.className = 'topbar-auth';
    slot.innerHTML = '<a class="button ghost" href="/connexion" style="min-height:36px;padding:7px 14px">Se connecter</a>'
      + '<a class="button" href="/inscription" style="min-height:36px;padding:7px 14px">Créer un compte</a>';
    window.renderIcons(slot);
  }

  function renderUser(u){
    var slot = document.getElementById('user-slot');
    if(!slot) return;
    var plan = (u.plan && u.plan.id) || u.plan_id || 'gratuit';
    var planNom = (u.plan && u.plan.nom) || plan;
    var name = u.nom || u.email || 'Mon compte';
    var avHtml = u.avatar_url
      ? '<img src="'+String(u.avatar_url).replace(/"/g,'&quot;')+'" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:50%">'
      : initials(u.nom||u.email);
    slot.className = 'user-menu';
    slot.innerHTML =
      '<div class="user-avatar" style="overflow:hidden">'+avHtml+'</div>'
      +'<div class="user-info"><strong>'+name+'</strong><span class="plan-badge '+plan+'">'+planNom+'</span></div>'
      +'<div class="user-dropdown" id="user-dd">'
      +'<div class="dd-head"><strong>'+name+'</strong><span>'+(u.email||'')+'</span></div>'
      +'<a href="/tableau-de-bord"><i data-icon="house" data-size="16"></i> Tableau de bord</a>'
      +'<a href="/espace"><i data-icon="building2" data-size="16"></i> Mon espace &amp; Équipe</a>'
      +'<a href="/compte"><i data-icon="user" data-size="16"></i> Mon compte &amp; Clés API</a>'
      +'<a href="/espace#support"><i data-icon="life-buoy" data-size="16"></i> Support &amp; Tickets</a>'
      +(plan==='gratuit' ? '<a href="/tarifs"><i data-icon="sparkles" data-size="16"></i> Passer à Pro</a>' : '')
      +'<button type="button" id="logout-btn"><i data-icon="log-out" data-size="16"></i> Déconnexion</button>'
      +'</div>';
    window.renderIcons(slot);
    var dd = slot.querySelector('#user-dd');
    slot.addEventListener('click', function(e){ if(e.target.closest('#logout-btn')) return; dd.classList.toggle('open'); });
    document.addEventListener('click', function(e){ if(!slot.contains(e.target)) dd.classList.remove('open'); });
    var lo = slot.querySelector('#logout-btn');
    if(lo) lo.addEventListener('click', function(){
      fetch('/api/auth/logout', {method:'POST', credentials:'include'}).then(function(){ location.href='/accueil'; });
    });
  }

  // Remplir dynamiquement l'encart latéral depuis /api/stats
  fetch('/api/stats').then(function(r){ return r.ok ? r.json() : null; }).then(function(s){
    if(!s) return;
    var c = document.getElementById('vbf-sb-counts');
    var a = document.getElementById('vbf-sb-amount');
    if(c) c.textContent = Number(s.total_annonces||0).toLocaleString('fr-FR')+' marchés · '+((s.sectors&&s.sectors.length)||0)+' secteurs';
    if(a && s.budget_formate) a.textContent = s.budget_formate;
  }).catch(function(){});

  function markLocks(entitled){
    sidebar.querySelectorAll('.nav-link').forEach(function(a){
      var item = NAV.filter(function(n){ return a.getAttribute('href')===n.href; })[0];
      if(item && item.feature && !entitled(item.feature)){
        if(!a.querySelector('.nav-lock')){
          var i=document.createElement('i'); i.setAttribute('data-icon','lock'); i.setAttribute('data-size','14'); i.className='nav-lock';
          a.appendChild(i); window.renderIcons(a);
        }
      }
    });
  }

  function gateOverlay(connected, feature){
    var nextParam = encodeURIComponent(location.pathname + location.search);
    var card = connected
      ? '<h2>Passez à une offre supérieure</h2><p>Cette section est incluse dans les offres Pro et Entreprise.</p>'
        +'<div class="vbf-gate-actions"><a class="button" href="/tarifs">Voir les offres</a><a class="button ghost" href="/tableau-de-bord">Retour au tableau de bord</a></div>'
      : '<h2>Compte requis pour accéder à l’application</h2><p>Connectez-vous avec Google ou créez votre compte gratuit en 30 secondes.</p>'
        +'<div class="vbf-gate-actions" style="flex-direction:column;gap:10px">'
        +'<button type="button" class="button" id="vbf-gate-google" style="width:100%;justify-content:center;gap:8px;background:#fff;color:#0f172a;border:1px solid var(--line)">'
        +'<svg width="16" height="16" viewBox="0 0 24 24"><path fill="#4285F4" d="M23.7 12.3c0-.8-.1-1.6-.2-2.3H12v4.5h6.6c-.3 1.5-1.1 2.8-2.4 3.6v3h3.9c2.3-2.1 3.6-5.2 3.6-8.8z"/><path fill="#34A853" d="M12 24c3.2 0 6-1.1 8-2.9l-3.9-3c-1.1.7-2.5 1.2-4.1 1.2-3.1 0-5.8-2.1-6.7-5H1.3v3.1C3.3 21.3 7.3 24 12 24z"/><path fill="#FBBC05" d="M5.3 14.3c-.2-.7-.4-1.5-.4-2.3s.1-1.6.4-2.3V6.6H1.3C.5 8.2 0 10 0 12s.5 3.8 1.3 5.4l4-3.1z"/><path fill="#EA4335" d="M12 4.8c1.8 0 3.3.6 4.6 1.8l3.4-3.4C18 1.2 15.2 0 12 0 7.3 0 3.3 2.7 1.3 6.6l4 3.1c.9-2.9 3.6-4.9 6.7-4.9z"/></svg>'
        +'<span>Continuer avec Google</span></button>'
        +'<div style="display:flex;gap:8px;width:100%">'
        +'<a class="button" style="flex:1;justify-content:center" href="/connexion?next='+nextParam+'">Se connecter</a>'
        +'<a class="button secondary-button" style="flex:1;justify-content:center" href="/inscription?next='+nextParam+'">Créer un compte</a>'
        +'</div>'
        +'<a class="link" style="font-size:12.5px;margin-top:2px" href="/accueil">← Retour à la page d’accueil</a>'
        +'</div>';
    var el=document.createElement('div'); el.className='vbf-gate-overlay';
    el.innerHTML='<div class="vbf-gate-card"><div class="vbf-gate-ico"><i data-icon="lock" data-size="28"></i></div>'+card+'</div>';
    document.body.appendChild(el); window.renderIcons(el);
    var gBtn = document.getElementById('vbf-gate-google');
    if (gBtn){
      gBtn.addEventListener('click', function(){
        var nextUrl = location.pathname + location.search;
        if (window.VBF_AUTH && window.VBF_AUTH.signInWithGoogle){
          window.VBF_AUTH.signInWithGoogle(nextUrl, gBtn);
        } else {
          var s = document.createElement('script');
          s.src = '/assets/auth.js';
          s.onload = function(){ window.VBF_AUTH && window.VBF_AUTH.signInWithGoogle(nextUrl, gBtn); };
          document.head.appendChild(s);
        }
      });
    }
  }

  var appEl = document.getElementById('app');
  var requires = appEl && appEl.dataset ? appEl.dataset.requires : '';

  fetch('/api/auth/me', {credentials:'include'})
    .then(function(r){ return r.ok ? r.json() : null; })
    .then(function(d){
      var u = d && d.user;
      if(u){
        FEAT_PLAN = (u.plan && u.plan.features) || {};
        renderUser(u);
        var entitled = function(f){ return !!FEAT_PLAN[f]; };
        markLocks(entitled);
        initNotifs();
        if(requires && !entitled(requires)) gateOverlay(true, requires);
      } else {
        renderAnon();
        markLocks(function(){ return false; });
        gateOverlay(false, requires || 'account');
      }
    })
    .catch(function(){ renderAnon(); gateOverlay(false, requires || 'account'); });
})();
