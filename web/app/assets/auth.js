// auth.js — parcours d'authentification complet (Email + Google OAuth).
// S'appuie sur window.VBF (session.js) et /api/auth/config.
(function(){
  function qp(name){ try { return new URLSearchParams(location.search).get(name); } catch(e){ return null; } }
  function safeNext(raw){
    if (!raw || typeof raw !== 'string') return '';
    var s = raw.trim();
    if (!s.startsWith('/') || s.startsWith('//') || s.indexOf('://') > -1 || s.indexOf('\\') > -1) return '';
    if (/\.html(?:$|\?|#)/i.test(s)) return '';
    return s;
  }

  function showError(form, msg){
    var box = form ? form.querySelector('[data-error]') : document.querySelector('[data-error]');
    if (box){ box.textContent = msg; box.hidden = false; }
    else if (window.toast) window.toast(msg);
    else if (window.VBF && VBF.toast) VBF.toast(msg, true);
  }
  function clearError(form){
    var box = form ? form.querySelector('[data-error]') : null;
    if (box){ box.hidden = true; box.textContent=''; }
  }
  function val(form, name){ var f = form.querySelector('[name="'+name+'"]'); return f ? f.value.trim() : ''; }

  function setLoading(btn, on){
    if (!btn) return;
    if (on){ btn.dataset._label = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Veuillez patienter…'; }
    else { btn.disabled = false; if (btn.dataset._label) btn.innerHTML = btn.dataset._label; }
  }

  function humanError(err){
    if (err && err.data){
      var d = err.data.detail;
      if (typeof d === 'string') return d;
      if (d && d.message) return d.message;
      if (Array.isArray(d) && d[0] && d[0].msg) return d[0].msg;
    }
    return "Une erreur est survenue. Réessayez.";
  }

  var _cfgPromise = null;
  function getAuthConfig(){
    if (!_cfgPromise){
      _cfgPromise = fetch('/api/auth/config').then(function(r){ return r.ok ? r.json() : {}; }).catch(function(){ return {}; });
    }
    return _cfgPromise;
  }

  function loadSupabaseSdk(){
    if (window.supabase && window.supabase.createClient) return Promise.resolve(window.supabase);
    return new Promise(function(resolve, reject){
      var s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2';
      s.onload = function(){ resolve(window.supabase); };
      s.onerror = function(){ reject(new Error('Service Google momentanement indisponible')); };
      document.head.appendChild(s);
    });
  }

  function signInWithGoogle(nextUrl, triggerBtn){
    if (triggerBtn) setLoading(triggerBtn, true);
    return getAuthConfig().then(function(cfg){
      if (!cfg || !cfg.supabase_enabled){
        if (triggerBtn) setLoading(triggerBtn, false);
        showError(
          triggerBtn ? triggerBtn.closest('form, .auth-card, main') : null,
          "La connexion Google n'est pas activée pour le moment. Utilisez la connexion par email ci-dessous."
        );
        return;
      }
      return loadSupabaseSdk().then(function(sb){
        var client = sb.createClient(cfg.supabase_url, cfg.supabase_anon_key);
        var target = safeNext(nextUrl) || safeNext(qp('next'));
        var cb = location.origin + '/auth-callback' + (target ? ('?next=' + encodeURIComponent(target)) : '');
        return client.auth.signInWithOAuth({
          provider: 'google',
          options: {
            redirectTo: cb,
            queryParams: { access_type: 'offline', prompt: 'select_account' }
          }
        }).then(function(res){
          if (res && res.error) throw res.error;
        });
      });
    }).catch(function(err){
      if (triggerBtn) setLoading(triggerBtn, false);
      showError(null, (err && err.message) || "Impossible de lancer la connexion Google.");
    });
  }

  window.VBF_AUTH = {
    getConfig: getAuthConfig,
    signInWithGoogle: signInWithGoogle
  };

  // Câbler tous les boutons "Continuer avec Google"
  document.querySelectorAll('[data-google-auth]').forEach(function(btn){
    btn.addEventListener('click', function(){
      signInWithGoogle(btn.getAttribute('data-next') || qp('next'), btn);
    });
  });

  // Câbler les formulaires email / mot de passe
  document.querySelectorAll('form[data-auth]').forEach(function(form){
    form.addEventListener('submit', function(e){
      e.preventDefault();
      clearError(form);
      var kind = form.dataset.auth;
      var btn = form.querySelector('button[type=submit]');
      setLoading(btn, true);

      var done = function(){ setLoading(btn, false); };
      var fail = function(err){ done(); showError(form, humanError(err)); };

      if (kind === 'login'){
        window.VBF.api('/api/auth/login', {body:{email:val(form,'email'), password:val(form,'password')}})
          .then(function(){ location.href = safeNext(qp('next')) || '/tableau-de-bord'; })
          .catch(fail);
      } else if (kind === 'register'){
        window.VBF.api('/api/auth/register', {body:{
          email:val(form,'email'), password:val(form,'password'),
          nom:val(form,'nom'), organisation:val(form,'organisation'), telephone:val(form,'telephone')
        }})
          .then(function(){
            var next = safeNext(qp('next'));
            location.href = next || '/espace?onboarding=1';
          })
          .catch(fail);
      } else if (kind === 'forgot'){
        window.VBF.api('/api/auth/forgot-password', {body:{email:val(form,'email')}})
          .then(function(d){
            done();
            var ok = form.querySelector('[data-success]');
            if (ok){ ok.textContent = (d && d.message) || 'Vérifiez votre boîte mail.'; ok.hidden = false; }
            form.querySelectorAll('input,button').forEach(function(x){ x.disabled = true; });
          })
          .catch(fail);
      }
    });
  });

  // Si déjà connecté sur login/register, proposer d'aller directement au tableau de bord.
  var hint = document.querySelector('[data-already]');
  if (hint && window.VBF){
    window.VBF.me().then(function(u){ if (u){ hint.hidden = false; } });
  }
})();
