// pwa.js — Enregistrement Service Worker & invitation d'installation mobile Veille BF
(function () {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js').catch(function () {});
    });
  }

  var deferredPrompt = null;
  var DISMISS_KEY = 'vbf_pwa_dismiss_ts';

  function isDismissed() {
    try {
      var ts = Number(localStorage.getItem(DISMISS_KEY) || 0);
      return ts && (Date.now() - ts) < 7 * 86400000;
    } catch (_) { return false; }
  }

  function isStandalone() {
    return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  }

  function showInstallBanner() {
    if (isStandalone() || isDismissed() || document.getElementById('vbf-pwa-bar')) return;
    var bar = document.createElement('div');
    bar.id = 'vbf-pwa-bar';
    bar.style.cssText = 'position:fixed;left:12px;right:12px;bottom:14px;z-index:9998;max-width:420px;margin:0 auto;background:#0f172a;color:#fff;border-radius:14px;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 14px 30px rgba(15,23,42,.35);font-family:system-ui,-apple-system,sans-serif';
    bar.innerHTML = ''
      + '<div style="display:flex;align-items:center;gap:10px;min-width:0">'
      + '<img src="/assets/icons/icon-192.png" alt="Veille BF" style="width:36px;height:36px;border-radius:9px;flex-shrink:0">'
      + '<div style="min-width:0"><strong style="display:block;font-size:13px;line-height:1.2">Installer Veille BF</strong><span style="display:block;font-size:11.5px;color:#cbd5e1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">Accès rapide mobile aux marchés</span></div>'
      + '</div>'
      + '<div style="display:flex;align-items:center;gap:6px;flex-shrink:0">'
      + '<button type="button" id="vbf-pwa-install" style="background:#10b981;color:#fff;border:0;border-radius:8px;padding:7px 12px;font-size:12px;font-weight:700;cursor:pointer">Installer</button>'
      + '<button type="button" id="vbf-pwa-close" aria-label="Fermer" style="background:transparent;color:#94a3b8;border:0;padding:4px 6px;font-size:16px;cursor:pointer;line-height:1">✕</button>'
      + '</div>';
    document.body.appendChild(bar);
    document.getElementById('vbf-pwa-close').addEventListener('click', function () {
      try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (_) {}
      bar.remove();
    });
    document.getElementById('vbf-pwa-install').addEventListener('click', function () {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      deferredPrompt.userChoice.then(function () {
        deferredPrompt = null;
        bar.remove();
      });
    });
  }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    deferredPrompt = e;
    setTimeout(showInstallBanner, 2500);
  });
})();
