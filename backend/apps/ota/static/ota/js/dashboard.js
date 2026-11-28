const BASE_PATH = (window.OTA_CONFIG && typeof window.OTA_CONFIG.basePath === 'string')
  ? window.OTA_CONFIG.basePath
  : '/ota';

let currentAppId = (window.OTA_CONFIG && window.OTA_CONFIG.currentAppId)
  ? window.OTA_CONFIG.currentAppId
  : '';
let appsList = [];
let allPatchesData = [];
let allStoreReleasesData = [];
let allBetaReleasesData = [];
let confirmResolver = null;
let cliVersionTouched = false;

const VIEWS = {
  dashboard: { title: 'داشبورد', pageTitle: 'داشبورد' },
  rollback: { title: 'پچ‌ها و رول‌بک', pageTitle: 'پچ‌ها و رول‌بک' },
  store: { title: 'انتشار کافه‌بازار', pageTitle: 'انتشار کافه‌بازار' },
  telemetry: { title: 'تله‌متری و شبیه‌ساز', pageTitle: 'تله‌متری و شبیه‌ساز' },
  publisher: { title: 'دستور CLI انتشار', pageTitle: 'دستور CLI انتشار' },
  apps: { title: 'اپلیکیشن‌ها', pageTitle: 'اپلیکیشن‌ها' }
};

function getCookie(name) {
  const value = `; ${document.cookie}`;
  const parts = value.split(`; ${name}=`);
  if (parts.length === 2) return parts.pop().split(';').shift();
  return '';
}

function getCsrfToken() {
  return (window.OTA_CONFIG && window.OTA_CONFIG.csrfToken) || getCookie('csrftoken') || '';
}

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

async function apiFetch(url, options = {}) {
  const opts = { ...options };
  const method = (opts.method || 'GET').toUpperCase();
  opts.headers = { ...(opts.headers || {}) };
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    opts.headers['X-CSRFToken'] = getCsrfToken();
  }
  const res = await fetch(url, opts);
  if (res.status === 401) {
    window.location.href = `/admin/login/?next=${encodeURIComponent(window.location.pathname)}`;
    throw new Error('نیاز به ورود مدیر');
  }
  if (res.status === 403) {
    throw new Error('خطای دسترسی یا توکن امنیتی (CSRF). صفحه را یک‌بار رفرش کنید.');
  }
  return res;
}

async function parseJsonResponse(res) {
  const text = await res.text();
  try {
    return JSON.parse(text);
  } catch (e) {
    throw new Error(`پاسخ نامعتبر از سرور (کد ${res.status})`);
  }
}

function setButtonBusy(btn, busy, busyText) {
  if (!btn) return;
  if (busy) {
    if (!btn.dataset.origText) btn.dataset.origText = btn.textContent;
    btn.disabled = true;
    btn.style.opacity = '0.6';
    btn.style.cursor = 'not-allowed';
    if (busyText) btn.textContent = busyText;
  } else {
    btn.disabled = false;
    btn.style.opacity = '';
    btn.style.cursor = '';
    if (btn.dataset.origText) {
      btn.textContent = btn.dataset.origText;
      delete btn.dataset.origText;
    }
  }
}

function confirmAction(title, message, isDanger = false) {
  const modal = document.getElementById('confirm-action-modal');
  const titleEl = document.getElementById('confirm-modal-title');
  const msgEl = document.getElementById('confirm-modal-message');
  const okBtn = document.getElementById('confirm-modal-ok');
  if (!modal || !titleEl || !msgEl || !okBtn) {
    return Promise.resolve(window.confirm(message));
  }
  titleEl.textContent = title || 'تأیید عملیات';
  msgEl.textContent = message || '';
  okBtn.className = isDanger
    ? 'px-5 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg text-xs font-bold shadow-xs'
    : 'px-5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold shadow-xs';
  modal.classList.remove('hidden');
  return new Promise(resolve => {
    confirmResolver = resolve;
  });
}

function resolveConfirmModal(accepted) {
  const modal = document.getElementById('confirm-action-modal');
  if (modal) modal.classList.add('hidden');
  if (confirmResolver) {
    const fn = confirmResolver;
    confirmResolver = null;
    fn(Boolean(accepted));
  }
}

async function postJsonAction(url, payload, btn = null, busyText = 'در حال انجام...') {
  setButtonBusy(btn, true, busyText);
  try {
    const res = await apiFetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await parseJsonResponse(res);
    if (!data.ok) {
      setButtonBusy(btn, false);
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
      return null;
    }
    return data;
  } catch (e) {
    setButtonBusy(btn, false);
    showToast('خطا: ' + e.message, 'error');
    return null;
  }
}

function switchView(viewName, updateHistory = true) {
  if (viewName === 'releases') viewName = 'store';
  if (!VIEWS[viewName]) viewName = 'dashboard';

  document.querySelectorAll('.view-tab').forEach(el => {
    el.classList.add('hidden');
  });

  const target = document.getElementById('view-' + viewName);
  if (target) {
    target.classList.remove('hidden');
  }

  document.querySelectorAll('#sidebar-nav .nav-link').forEach(btn => {
    const v = btn.getAttribute('data-view');
    if (v === viewName) {
      btn.className = 'nav-link flex items-center justify-between px-3 py-2.5 rounded-xl bg-blue-600 text-white shadow-xs font-bold text-xs text-right w-full transition-all';
    } else {
      btn.className = 'nav-link flex items-center justify-between px-3 py-2.5 rounded-xl text-slate-600 hover:bg-slate-100 hover:text-slate-900 transition-all text-xs font-semibold text-right w-full';
    }
  });

  const pageBadge = document.getElementById('current-page-badge');
  if (pageBadge) {
    pageBadge.textContent = VIEWS[viewName].title;
  }
  document.title = `OTA | ${VIEWS[viewName].pageTitle}`;

  if (updateHistory) {
    try {
      history.replaceState(null, '', '#' + viewName);
    } catch (e) {
      window.location.hash = viewName;
    }
  }

  const sb = document.getElementById('main-sidebar');
  if (sb && !sb.classList.contains('translate-x-full')) {
    sb.classList.add('translate-x-full');
  }

  window.scrollTo({ top: 0, behavior: 'smooth' });

  if (viewName === 'rollback') {
    loadPatches();
  } else if (viewName === 'store') {
    loadStoreReleases();
    loadBetaApkReleases();
  } else if (viewName === 'telemetry' || viewName === 'dashboard') {
    loadTelemetry();
  } else if (viewName === 'apps') {
    renderAppsCards();
  }
}

function resolveInitialView() {
  const hash = window.location.hash.replace('#', '').trim();
  if (hash === 'releases') return 'store';
  if (hash && VIEWS[hash]) return hash;

  const pathSegments = window.location.pathname.split('/').filter(Boolean);
  const last = pathSegments.length > 0 ? pathSegments[pathSegments.length - 1] : '';
  if (last === 'cli') return 'publisher';
  if (last === 'releases') return 'store';
  if (last && VIEWS[last]) return last;

  return 'dashboard';
}

function showToast(msg, type = 'info') {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const t = document.createElement('div');
  const bg = type === 'success'
    ? 'bg-slate-900 text-emerald-400 border-emerald-500/50'
    : type === 'error'
      ? 'bg-red-700 text-white border-red-800'
      : 'bg-slate-900 text-white border-slate-700';
  t.className = `pointer-events-auto px-4 py-2.5 rounded-xl shadow-lg border text-xs flex items-center gap-2 transition-all duration-300 ${bg}`;
  t.textContent = msg;
  container.appendChild(t);
  setTimeout(() => {
    t.style.opacity = '0';
    setTimeout(() => t.remove(), 300);
  }, 3500);
}

window.addEventListener('DOMContentLoaded', () => {
  const genVer = document.getElementById('cli-gen-version');
  if (genVer) {
    genVer.addEventListener('input', () => { cliVersionTouched = true; });
  }
  loadApps();
  const initView = resolveInitialView();
  switchView(initView, false);

  window.addEventListener('hashchange', () => {
    const h = window.location.hash.replace('#', '').trim();
    if (h && (VIEWS[h] || h === 'releases')) {
      switchView(h, false);
    }
  });
});

async function loadApps() {
  try {
    const res = await apiFetch(`${BASE_PATH}/api/apps`);
    appsList = await res.json();

    if (!appsList.find(a => a.app_id === currentAppId) && appsList.length > 0) {
      currentAppId = appsList[0].app_id;
    }

    renderCurrentAppHeader();
    await Promise.all([loadPatches(), loadStoreReleases(), loadBetaApkReleases(), loadTelemetry()]);
    renderAppsCards();
  } catch (e) {
    showToast('خطا در دریافت لیست برنامه‌ها: ' + e.message, 'error');
  }
}

function getCurrentAppObject() {
  return appsList.find(a => a.app_id === currentAppId) || (appsList.length > 0 ? appsList[0] : null);
}

function renderCurrentAppHeader() {
  const app = getCurrentAppObject();
  const hName = document.getElementById('header-app-name');
  const hId = document.getElementById('header-app-id');
  if (!app) {
    if (hName) hName.textContent = 'برنامه‌ای ثبت نشده';
    if (hId) hId.textContent = '';
    updateCliCommands();
    return;
  }
  if (hName) hName.textContent = app.name;
  if (hId) hId.textContent = app.app_id;
  updateCliCommands();
}

function suggestNextVersionFromPatches() {
  if (!allPatchesData || allPatchesData.length === 0) {
    return (window.OTA_CONFIG && window.OTA_CONFIG.suggestedNextVersion) || '1.0.1';
  }
  let best = '1.0.0';
  const toTuple = v => String(v || '').split('.').map(x => parseInt(x, 10) || 0);
  allPatchesData.forEach(p => {
    const a = toTuple(p.version);
    const b = toTuple(best);
    for (let i = 0; i < Math.max(a.length, b.length); i++) {
      if ((a[i] || 0) > (b[i] || 0)) {
        best = p.version;
        break;
      }
      if ((a[i] || 0) < (b[i] || 0)) break;
    }
  });
  const parts = String(best).split('.').filter(x => /^\d+$/.test(x));
  if (parts.length >= 3) {
    parts[parts.length - 1] = String(parseInt(parts[parts.length - 1], 10) + 1);
    return parts.join('.');
  }
  return '1.0.2';
}

function updateCliCommands() {
  const appId = currentAppId || 'quran_tafakor';
  const serverUrl = (window.OTA_CONFIG && window.OTA_CONFIG.publicBaseUrl) || window.location.origin;
  const verInput = document.getElementById('cli-gen-version');
  if (verInput && !cliVersionTouched) {
    verInput.value = suggestNextVersionFromPatches();
  }
  const version = (verInput && verInput.value.trim()) || '1.0.4';
  const channel = (document.getElementById('cli-gen-channel')?.value) || 'beta';
  const baseRel = (document.getElementById('cli-gen-base')?.value || '').trim();
  const notes = ((document.getElementById('cli-gen-notes')?.value || '').trim() || 'رفع ایرادات و بهبود عملکرد').replace(/"/g, '\\"');
  const isForce = Boolean(document.getElementById('cli-gen-force')?.checked);
  const skipBuild = Boolean(document.getElementById('cli-gen-skip-build')?.checked);
  const packOnly = Boolean(document.getElementById('cli-gen-pack-only')?.checked);

  let cmd = `python tool/publish_patch.py --app-id ${appId} --version ${version} --channel ${channel} --notes "${notes}"`;
  if (baseRel) cmd += ` --base-release ${baseRel}`;
  if (isForce) cmd += ' --force';
  if (skipBuild) cmd += ' --skip-build';
  if (packOnly) {
    cmd += ' --pack-only';
  } else {
    cmd += ` --server ${serverUrl} --api-key <OTA_API_KEY>`;
  }

  const outEl = document.getElementById('cli-patch-generated');
  if (outEl) outEl.textContent = cmd;

  const apkVer = (document.getElementById('cli-apk-version')?.value || '').trim() || '1.0.2';
  const apkCode = (document.getElementById('cli-apk-code')?.value || '').trim() || '8';
  const apkNotes = ((document.getElementById('cli-apk-notes')?.value || '').trim() || 'نسخه آزمایشی کارفرما').replace(/"/g, '\\"');
  const apkEl = document.getElementById('cli-apk-beta-generated');
  if (apkEl) {
    apkEl.textContent = `python tool/upload_apk_release.py --app-id ${appId} --version ${apkVer} --code ${apkCode} --channel beta --notes "${apkNotes}" --server ${serverUrl} --api-key <OTA_API_KEY>`;
  }
}

function toggleSidebar() {
  const sb = document.getElementById('main-sidebar');
  if (!sb) return;
  sb.classList.toggle('translate-x-full');
}

function getChannelBadge(channel) {
  if (channel === 'beta') {
    return '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-800 border border-amber-200">Beta</span>';
  }
  return '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">Stable</span>';
}

function getPatchStatusBadge(status) {
  if (status === 'active') {
    return '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">فعال</span>';
  }
  if (status === 'disabled') {
    return '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-red-100 text-red-700 border border-red-200">غیرفعال</span>';
  }
  return '<span class="px-2 py-0.5 rounded text-[10px] text-slate-600 bg-slate-100 border border-slate-200 font-semibold">آرشیو</span>';
}

function findRollbackCandidate(channel, activePatch) {
  if (!activePatch) return null;
  const targetVc = activePatch.target_version_code;
  return allPatchesData.find(p =>
    p.id !== activePatch.id &&
    p.channel === channel &&
    p.status === 'archived' &&
    (!targetVc || !p.target_version_code || p.target_version_code === targetVc)
  ) || null;
}

function updateDashboardChannelCards() {
  const stablePatch = allPatchesData.find(p => p.status === 'active' && p.channel === 'stable');
  const betaPatch = allPatchesData.find(p => p.status === 'active' && p.channel === 'beta');
  const stablePrev = findRollbackCandidate('stable', stablePatch);
  const betaPrev = findRollbackCandidate('beta', betaPatch);

  const stableStore = allStoreReleasesData.find(r => r.is_active === 1 && r.channel === 'stable');
  const betaStore = allStoreReleasesData.find(r => r.is_active === 1 && r.channel === 'beta');
  const betaApk = allBetaReleasesData.find(r => r.is_active === 1 && r.channel === 'beta');

  // Health Alert if active stable patch has failures or rollbacks
  const alertBox = document.getElementById('dashboard-health-alert');
  const alertMsg = document.getElementById('dashboard-health-alert-msg');
  if (alertBox && alertMsg) {
    if (stablePatch && stablePatch.telemetry && (stablePatch.telemetry.rollback > 0 || stablePatch.telemetry.failed > 0)) {
      alertBox.classList.remove('hidden');
      alertMsg.textContent = `برای پچ فعال v${stablePatch.version} تاکنون ${stablePatch.telemetry.rollback} رول‌بک خودکار و ${stablePatch.telemetry.failed} خطای نصب گزارش شده است.`;
    } else {
      alertBox.classList.add('hidden');
    }
  }

  // Stable card
  const spEl = document.getElementById('stable-patch-version');
  const spMeta = document.getElementById('stable-patch-meta');
  const ssEl = document.getElementById('stable-store-version');
  const btnRbStablePrev = document.getElementById('btn-rollback-stable-prev');
  const btnRbStableStore = document.getElementById('btn-rollback-stable-store');

  if (spEl) spEl.textContent = stablePatch ? `v${stablePatch.version}` : 'نسخه خام استور';
  if (spMeta) {
    spMeta.textContent = stablePatch
      ? `بیلد ${stablePatch.target_version_code} — ${stablePatch.is_force ? 'اجباری' : 'اختیاری'} (${stablePatch.download_count || 0} دانلود)`
      : '-';
  }
  if (ssEl) {
    ssEl.textContent = stableStore
      ? `v${stableStore.version_string} (Build ${stableStore.build_number}) — ${stableStore.is_mandatory ? 'اجباری' : 'اختیاری'}`
      : '-';
  }
  if (btnRbStablePrev) {
    btnRbStablePrev.classList.toggle('hidden', !stablePrev);
    if (stablePrev) {
      setButtonBusy(btnRbStablePrev, false);
      btnRbStablePrev.textContent = `رول‌بک به v${stablePrev.version}`;
    }
  }
  if (btnRbStableStore) {
    btnRbStableStore.classList.toggle('hidden', !stablePatch);
    if (stablePatch) setButtonBusy(btnRbStableStore, false);
  }

  // Beta card
  const bpEl = document.getElementById('beta-patch-version');
  const bpMeta = document.getElementById('beta-patch-meta');
  const bsEl = document.getElementById('beta-store-version');
  const baEl = document.getElementById('beta-apk-version');
  const btnPromotePatch = document.getElementById('btn-promote-beta-patch');
  const btnPromoteStore = document.getElementById('btn-promote-beta-store');
  const btnRbBetaPrev = document.getElementById('btn-rollback-beta-prev');
  const btnRbBetaStore = document.getElementById('btn-rollback-beta-store');
  const btnDeactBetaApk = document.getElementById('btn-deactivate-beta-apk');

  if (bpEl) bpEl.textContent = betaPatch ? `v${betaPatch.version}` : 'همگام با Stable';
  if (bpMeta) {
    bpMeta.textContent = betaPatch
      ? `بیلد ${betaPatch.target_version_code} — ${betaPatch.download_count || 0} دانلود`
      : '-';
  }
  if (bsEl) {
    bsEl.textContent = betaStore
      ? `v${betaStore.version_string} (Build ${betaStore.build_number}) — ${betaStore.is_mandatory ? 'اجباری' : 'اختیاری'}`
      : '-';
  }
  if (baEl) {
    baEl.textContent = betaApk
      ? `v${betaApk.version_name} (Build ${betaApk.version_code})`
      : '-';
  }
  if (btnDeactBetaApk) {
    btnDeactBetaApk.classList.toggle('hidden', !betaApk);
    if (betaApk) setButtonBusy(btnDeactBetaApk, false);
  }
  if (btnPromotePatch) {
    if (betaPatch) {
      btnPromotePatch.classList.remove('hidden');
      btnPromotePatch.disabled = false;
      btnPromotePatch.style.opacity = '';
      btnPromotePatch.style.cursor = '';
      btnPromotePatch.className = 'h-8 px-3 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold transition-colors';
      btnPromotePatch.textContent = 'تأیید و انتشار پچ در Stable';
    } else if (stablePatch) {
      btnPromotePatch.classList.remove('hidden');
      btnPromotePatch.disabled = true;
      btnPromotePatch.style.opacity = '0.55';
      btnPromotePatch.style.cursor = 'not-allowed';
      btnPromotePatch.className = 'h-8 px-3 bg-slate-200 text-slate-600 rounded-lg text-xs font-bold';
      btnPromotePatch.textContent = 'تأیید و منتشر شده در Stable';
    } else {
      btnPromotePatch.classList.add('hidden');
    }
  }
  if (btnPromoteStore) {
    btnPromoteStore.classList.toggle('hidden', !betaStore);
    if (betaStore) {
      setButtonBusy(btnPromoteStore, false);
      btnPromoteStore.textContent = `انتشار کافه‌بازار v${betaStore.version_string} در Stable`;
    }
  }
  if (btnRbBetaPrev) {
    btnRbBetaPrev.classList.toggle('hidden', !betaPrev);
    if (betaPrev) {
      setButtonBusy(btnRbBetaPrev, false);
      btnRbBetaPrev.textContent = `رول‌بک به v${betaPrev.version}`;
    }
  }
  if (btnRbBetaStore) {
    btnRbBetaStore.classList.toggle('hidden', !betaPatch);
    if (betaPatch) setButtonBusy(btnRbBetaStore, false);
  }

  // Quick Rollback Strip inside Rollback Tab
  const rbStableTxt = document.getElementById('rb-strip-stable');
  const rbBetaTxt = document.getElementById('rb-strip-beta');
  const rbBtnStablePrev = document.getElementById('rb-btn-stable-prev');
  const rbBtnStableStore = document.getElementById('rb-btn-stable-store');
  const rbBtnBetaPrev = document.getElementById('rb-btn-beta-prev');
  const rbBtnBetaStore = document.getElementById('rb-btn-beta-store');

  if (rbStableTxt) {
    rbStableTxt.textContent = stablePatch
      ? `فعال: v${stablePatch.version}` + (stablePrev ? ` (قابل برگشت به v${stablePrev.version})` : ' (بدون نسخه آرشیو قبلی)')
      : 'پچ فعالی ندارد (نسخه خام استور)';
  }
  if (rbBetaTxt) {
    rbBetaTxt.textContent = betaPatch
      ? `فعال: v${betaPatch.version}` + (betaPrev ? ` (قابل برگشت به v${betaPrev.version})` : '')
      : 'همگام با Stable';
  }
  if (rbBtnStablePrev) {
    rbBtnStablePrev.classList.toggle('hidden', !stablePrev);
    if (stablePrev) {
      setButtonBusy(rbBtnStablePrev, false);
      rbBtnStablePrev.textContent = `بازگشت از v${stablePatch.version} به v${stablePrev.version}`;
    }
  }
  if (rbBtnStableStore) {
    rbBtnStableStore.classList.toggle('hidden', !stablePatch);
    if (stablePatch) setButtonBusy(rbBtnStableStore, false);
  }
  if (rbBtnBetaPrev) {
    rbBtnBetaPrev.classList.toggle('hidden', !betaPrev);
    if (betaPrev) {
      setButtonBusy(rbBtnBetaPrev, false);
      rbBtnBetaPrev.textContent = `بازگشت به v${betaPrev.version}`;
    }
  }
  if (rbBtnBetaStore) {
    rbBtnBetaStore.classList.toggle('hidden', !betaPatch);
    if (betaPatch) setButtonBusy(rbBtnBetaStore, false);
  }
}

function promoteActiveBetaPatch(btn) {
  const betaPatch = allPatchesData.find(p => p.status === 'active' && p.channel === 'beta');
  if (!betaPatch) {
    showToast('پچ فعال در کانال Beta یافت نشد.', 'error');
    return;
  }
  promotePatch(betaPatch.id, betaPatch.version, btn);
}

function promoteActiveBetaStore(btn) {
  const betaStore = allStoreReleasesData.find(r => r.is_active === 1 && r.channel === 'beta');
  if (!betaStore) {
    showToast('اعلان کافه‌بازار فعال در کانال Beta یافت نشد.', 'error');
    return;
  }
  promoteStoreRelease(betaStore.id, betaStore.version_string, btn);
}

function filterPatchesTable() {
  const q = (document.getElementById('search-patches')?.value || '').trim().toLowerCase();
  const ch = document.getElementById('filter-patch-channel')?.value || 'all';
  const st = document.getElementById('filter-patch-status')?.value || 'all';
  const filtered = allPatchesData.filter(p => {
    if (ch !== 'all' && p.channel !== ch) return false;
    if (st !== 'all' && p.status !== st) return false;
    if (!q) return true;
    return (p.version && p.version.toLowerCase().includes(q)) ||
      (p.release_notes && p.release_notes.toLowerCase().includes(q)) ||
      (p.md5 && p.md5.toLowerCase().includes(q)) ||
      String(p.target_version_code).includes(q);
  });
  renderPatchesTable(filtered);
}

function renderDashboardRecentTable(patches) {
  const tbody = document.getElementById('dashboard-recent-table');
  if (!tbody) return;
  if (!patches || patches.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" class="text-center py-6 text-slate-400">هنوز هیچ پچی برای این برنامه ثبت نشده است.</td></tr>';
    return;
  }
  const recents = patches.slice(0, 5);
  tbody.innerHTML = recents.map(p => {
    const policyBadge = p.is_force === 1
      ? '<span class="text-red-600 font-bold">اجباری</span>'
      : '<span class="text-slate-500">اختیاری</span>';

    return `
      <tr class="hover:bg-slate-50/70 transition-colors">
        <td class="py-2.5 px-3 font-mono font-bold text-blue-600" dir="ltr">v${escapeHtml(p.version)}</td>
        <td class="py-2.5 px-3 text-center">${getChannelBadge(p.channel)}</td>
        <td class="py-2.5 px-3 text-center">${getPatchStatusBadge(p.status)}</td>
        <td class="py-2.5 px-3 text-center">${policyBadge}</td>
        <td class="py-2.5 px-3 text-center font-mono">${p.target_version_code} / ${p.download_count || 0}</td>
        <td class="py-2.5 px-3 text-slate-500 whitespace-nowrap font-mono" dir="ltr">${escapeHtml(p.created_at)}</td>
        <td class="py-2.5 px-3 text-slate-600 truncate max-w-xs">${escapeHtml(p.release_notes || '-')}</td>
      </tr>
    `;
  }).join('');
}

function renderPatchesTable(patches) {
  const tbody = document.getElementById('patches-table-body');
  if (!tbody) return;

  if (!patches || patches.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">هیچ پچی یافت نشد.</td></tr>';
    return;
  }

  tbody.innerHTML = patches.map(p => {
    const isActive = p.status === 'active';
    const isDisabled = p.status === 'disabled';
    const isForce = p.is_force === 1;
    const isBeta = p.channel === 'beta';
    const sizeKb = (p.size_bytes / 1024).toFixed(1);
    const rowClass = isActive ? 'bg-blue-50/40 font-semibold' : 'hover:bg-slate-50';

    const tel = p.telemetry || { success: 0, failed: 0, rollback: 0 };
    const totalTel = (tel.success || 0) + (tel.failed || 0) + (tel.rollback || 0);
    const telRate = totalTel > 0 ? Math.round((tel.success / totalTel) * 100) : null;
    const abiSummary = (p.artifacts && p.artifacts.length > 0)
      ? p.artifacts.map(a => a.abi).join(', ')
      : (p.target_abi || 'multi');

    return `
      <tr class="${rowClass} transition-colors">
        <td class="py-3 px-3">
          <div class="flex items-center gap-2">
            <span class="font-mono font-bold text-sm text-blue-600" dir="ltr">v${escapeHtml(p.version)}</span>
            ${getChannelBadge(p.channel)}
          </div>
        </td>
        <td class="py-3 px-3 text-center">${getPatchStatusBadge(p.status)}</td>
        <td class="py-3 px-3 text-center">
          <span class="font-mono text-slate-800 font-bold">بیلد ${p.target_version_code}</span>
          <button onclick="openPatchDetailsModal(${p.id})" class="text-blue-600 hover:underline text-[10px] block mx-auto font-mono" dir="ltr">${escapeHtml(abiSummary)} (${sizeKb} KB)</button>
        </td>
        <td class="py-3 px-3 text-center">
          <button onclick="toggleForce(${p.id}, this)" class="px-2 py-0.5 rounded text-[11px] font-bold border transition-colors ${isForce ? 'bg-red-100 text-red-700 border-red-200' : 'bg-slate-100 text-slate-600 border-slate-200 hover:bg-slate-200'}">
            ${isForce ? 'اجباری' : 'اختیاری'}
          </button>
        </td>
        <td class="py-3 px-3 text-center text-[11px] font-mono">
          <div class="text-slate-800 font-bold">${p.download_count || 0} دانلود ${telRate !== null ? `(${telRate}%)` : ''}</div>
          <div class="text-slate-500 text-[10px]">OK:${tel.success} | ERR:${tel.failed} | RB:${tel.rollback}</div>
        </td>
        <td class="py-3 px-3">
          <span class="text-slate-400 text-[10px] block font-mono" dir="ltr">${escapeHtml(p.created_at)}</span>
          <div class="flex items-center gap-1.5">
            <span class="text-slate-700 truncate max-w-xs block" title="${escapeHtml(p.release_notes || '')}">${escapeHtml(p.release_notes || '-')}</span>
            <button onclick="openEditPatchNotesModal(${p.id})" class="text-[10px] text-blue-600 hover:underline shrink-0">ویرایش</button>
          </div>
        </td>
        <td class="py-3 px-3 text-left whitespace-nowrap" dir="ltr">
          <div class="flex items-center gap-1.5 justify-end">
            <button class="h-7 px-2 bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 rounded-lg text-xs font-semibold" onclick="openPatchDetailsModal(${p.id})">
              جزئیات
            </button>
            ${isBeta && !isDisabled ? `
              <button class="h-7 px-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold transition-colors" onclick="promotePatchById(${p.id}, this)">
                انتشار در Stable
              </button>
            ` : ''}
            ${!isActive ? `
              <button class="h-7 px-2.5 bg-amber-600 hover:bg-amber-700 text-white rounded-lg text-xs font-bold transition-colors" onclick="activatePatch(${p.id}, '${escapeHtml(p.version)}', this)">
                رول‌بک به این نسخه
              </button>
            ` : ''}
            ${!isActive ? `
              <button class="h-7 px-2 bg-white hover:bg-slate-100 text-slate-600 border border-slate-200 rounded-lg text-xs" onclick="setPatchStatus(${p.id}, '${isDisabled ? 'archived' : 'disabled'}', this)">
                ${isDisabled ? 'بازگردانی' : 'غیرفعال'}
              </button>
            ` : ''}
            <button class="h-7 px-2 bg-white hover:bg-red-50 text-slate-500 hover:text-red-600 border border-slate-200 rounded-lg text-xs transition-colors" onclick="deletePatch(${p.id}, '${escapeHtml(p.version)}', this)">
              حذف
            </button>
          </div>
        </td>
      </tr>
    `;
  }).join('');
}

async function loadPatches(btn = null) {
  const tbody = document.getElementById('patches-table-body');
  if (btn) setButtonBusy(btn, true, '...');
  if (!currentAppId) {
    allPatchesData = [];
    if (tbody) tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">ابتدا یک برنامه ثبت یا انتخاب کنید.</td></tr>';
    renderDashboardRecentTable([]);
    updateDashboardChannelCards();
    const countEl = document.getElementById('table-patch-count');
    if (countEl) countEl.textContent = '0 نسخه';
    if (btn) setButtonBusy(btn, false);
    return;
  }

  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches?app_id=${encodeURIComponent(currentAppId)}`);
    allPatchesData = await res.json();

    const countEl = document.getElementById('table-patch-count');
    if (countEl) countEl.textContent = `${allPatchesData.length} نسخه`;

    updateDashboardChannelCards();
    renderDashboardRecentTable(allPatchesData);
    filterPatchesTable();
    updateCliCommands();
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="7" class="text-center py-6 text-red-600">خطا در بارگذاری پچ‌ها: ${escapeHtml(e.message)}</td></tr>`;
  } finally {
    if (btn) setButtonBusy(btn, false);
  }
}

function openPatchDetailsModal(patchId) {
  const p = allPatchesData.find(x => x.id === patchId);
  if (!p) return;
  const titleEl = document.getElementById('detail-patch-title');
  const bodyEl = document.getElementById('detail-patch-body');
  if (titleEl) titleEl.textContent = `v${p.version} (${p.channel})`;
  if (bodyEl) {
    const artifacts = p.artifacts || [];
    const artifactsHtml = artifacts.length > 0
      ? artifacts.map(a => `
          <div class="bg-slate-50 border border-slate-200 rounded-xl p-3 flex items-center justify-between gap-2 flex-wrap">
            <div>
              <span class="font-mono font-bold text-slate-900" dir="ltr">${escapeHtml(a.abi)}</span>
              <span class="text-[11px] text-slate-500 block font-mono" dir="ltr">MD5: ${escapeHtml(a.md5)}</span>
            </div>
            <div class="text-left font-mono text-[11px] text-slate-700" dir="ltr">
              <div>${(a.file_size / 1024).toFixed(1)} KB</div>
              <div class="text-slate-500">${a.download_count || 0} دانلود</div>
            </div>
          </div>
        `).join('')
      : `<div class="text-slate-500">MD5: <span class="font-mono">${escapeHtml(p.md5 || '-')}</span></div>`;

    bodyEl.innerHTML = `
      <div class="grid grid-cols-2 gap-2 bg-slate-50 border border-slate-200 rounded-xl p-3">
        <div><span class="text-slate-500">بیلد پایه:</span> <span class="font-mono font-bold">${escapeHtml(p.base_release || ('Build ' + p.target_version_code))}</span></div>
        <div><span class="text-slate-500">سیاست:</span> <span class="font-bold">${p.is_force ? 'اجباری' : 'اختیاری'}</span></div>
        <div><span class="text-slate-500">تعداد دانلود کل:</span> <span class="font-mono font-bold">${p.download_count || 0}</span></div>
        <div><span class="text-slate-500">تاریخ انتشار:</span> <span class="font-mono">${escapeHtml(p.created_at)}</span></div>
      </div>
      <div>
        <div class="font-bold text-slate-800 mb-1.5">یادداشت تغییرات:</div>
        <div class="bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-700">${escapeHtml(p.release_notes || 'بدون یادداشت')}</div>
      </div>
      <div>
        <div class="font-bold text-slate-800 mb-1.5">فایل‌های باینری هر معماری (Multi-ABI Artifacts):</div>
        <div class="space-y-2">${artifactsHtml}</div>
      </div>
    `;
  }
  document.getElementById('patch-details-modal').classList.remove('hidden');
}

function closePatchDetailsModal() {
  document.getElementById('patch-details-modal').classList.add('hidden');
}

function openEditPatchNotesModal(patchId) {
  const p = allPatchesData.find(x => x.id === patchId);
  if (!p) return;
  document.getElementById('input-notes-patch-id').value = p.id;
  document.getElementById('notes-patch-ver').textContent = `v${p.version}`;
  document.getElementById('input-notes-patch-text').value = p.release_notes || '';
  document.getElementById('edit-patch-notes-modal').classList.remove('hidden');
}

function closeEditPatchNotesModal() {
  document.getElementById('edit-patch-notes-modal').classList.add('hidden');
}

async function submitPatchNotes(e) {
  e.preventDefault();
  const patchId = parseInt(document.getElementById('input-notes-patch-id').value, 10);
  const notes = document.getElementById('input-notes-patch-text').value;
  const btn = document.getElementById('btn-save-patch-notes');
  const res = await postJsonAction(`${BASE_PATH}/api/patches/update_notes`, { patch_id: patchId, release_notes: notes }, btn, 'در حال ذخیره...');
  if (res) {
    setButtonBusy(btn, false);
    closeEditPatchNotesModal();
    showToast('یادداشت تغییرات پچ ذخیره شد.', 'success');
    await loadPatches();
  }
}

async function activatePatch(patchId, version, btn) {
  const ok = await confirmAction(
    'رول‌بک به نسخه انتخابی',
    `آیا مطمئن هستید که می‌خواهید نسخه v${version} را به‌عنوان پچ فعال کانال خودش (رول‌بک/فعال‌سازی) قرار دهید؟`,
    false
  );
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/patches/activate`, { app_id: currentAppId, patch_id: patchId }, btn, 'در حال رول‌بک...');
  if (res) {
    showToast(res.message || 'رول‌بک به پچ انتخابی انجام شد.', 'success');
    await loadApps();
  }
}

async function rollbackToPrevious(channel, btn) {
  const label = channel === 'beta' ? 'Beta' : 'Stable';
  const activePatch = allPatchesData.find(p => p.status === 'active' && p.channel === channel);
  const prevPatch = findRollbackCandidate(channel, activePatch);
  const msg = prevPatch
    ? `کانال ${label} از v${activePatch.version} به نسخه آرشیوشده قبلی v${prevPatch.version} بازمی‌گردد. ادامه می‌دهید؟`
    : `کانال ${label} به پچ آرشیوشده قبلی خود بازمی‌گردد. ادامه می‌دهید؟`;
  const ok = await confirmAction(`رول‌بک سریع ${label}`, msg, true);
  if (!ok) return;

  const res = await postJsonAction(
    `${BASE_PATH}/api/patches/rollback_previous`,
    {
      app_id: currentAppId,
      channel,
      target_version_code: activePatch ? activePatch.target_version_code : null
    },
    btn,
    'در حال بازگشت...'
  );
  if (res) {
    showToast(res.message || 'رول‌بک به پچ قبلی انجام شد.', 'success');
    await loadApps();
  }
}

async function rollbackToStore(channel, btn) {
  const label = channel === 'beta' ? 'Beta' : 'Stable';
  const msg = channel === 'beta'
    ? 'پچ‌های فعال Beta لغو می‌شوند و دستگاه‌های تستر با پچ Stable (یا در صورت نبود پچ Stable، نسخه پایه استور) همگام می‌شوند. ادامه می‌دهید؟'
    : 'تمامی پچ‌های فعال کانال Stable آرشیو می‌شوند و گوشی کاربران پس از استعلام به نسخه خام استور برمی‌گردد. مطمئن هستید؟';
  const ok = await confirmAction(`بازگشت کانال ${label}`, msg, true);
  if (!ok) return;

  const res = await postJsonAction(
    `${BASE_PATH}/api/patches/activate`,
    { app_id: currentAppId, patch_id: 0, channel },
    btn,
    'در حال بازگشت...'
  );
  if (res) {
    showToast(res.message || `کانال ${label} بازگردانده شد.`, 'success');
    await loadApps();
  }
}

function promotePatchById(patchId, btn) {
  const p = allPatchesData.find(x => x.id === patchId);
  if (p) promotePatch(p.id, p.version, btn);
}

async function promotePatch(patchId, version, btn) {
  const ok = await confirmAction(
    'تأیید و انتشار در Stable',
    `پچ v${version} به کانال Stable منتقل و برای همه کاربران عمومی فعال می‌شود. مطمئن هستید؟`,
    false
  );
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/patches/promote`, { app_id: currentAppId, patch_id: patchId }, btn, 'در حال تأیید...');
  if (res) {
    showToast(`پچ v${res.version} تأیید و در کانال Stable منتشر شد!`, 'success');
    await loadApps();
  }
}

async function toggleForce(patchId, btn) {
  const res = await postJsonAction(`${BASE_PATH}/api/patches/toggle_force`, { patch_id: patchId }, btn, '...');
  if (res) {
    showToast('سیاست پچ به‌روزرسانی شد.', 'info');
    await loadPatches();
  }
}

async function setPatchStatus(patchId, status, btn) {
  const res = await postJsonAction(`${BASE_PATH}/api/patches/set_status`, { patch_id: patchId, status }, btn, '...');
  if (res) {
    showToast('وضعیت پچ تغییر کرد.', 'info');
    await loadApps();
  }
}

async function deletePatch(patchId, version, btn) {
  const ok = await confirmAction(
    'حذف دائمی پچ',
    `آیا از حذف دائمی پچ v${version || patchId} و فایل‌های آن از سرور اطمینان دارید؟`,
    true
  );
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/patches/delete`, { patch_id: patchId }, btn, '...');
  if (res) {
    showToast('پچ با موفقیت حذف گردید.', 'info');
    await loadApps();
  }
}

// ==================== STORE / CAFE BAZAAR RELEASES ====================
async function loadStoreReleases(btn = null) {
  const tbody = document.getElementById('store-releases-table-body');
  if (btn) setButtonBusy(btn, true, '...');
  if (!currentAppId) {
    allStoreReleasesData = [];
    if (tbody) tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">ابتدا یک برنامه انتخاب کنید.</td></tr>';
    updateDashboardChannelCards();
    if (btn) setButtonBusy(btn, false);
    return;
  }

  try {
    const res = await apiFetch(`${BASE_PATH}/api/store_releases?app_id=${encodeURIComponent(currentAppId)}`);
    allStoreReleasesData = await res.json();
    updateDashboardChannelCards();

    const countEl = document.getElementById('table-store-count');
    if (countEl) countEl.textContent = `${allStoreReleasesData.length} نسخه`;
    if (!tbody) return;

    if (!allStoreReleasesData || allStoreReleasesData.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">هیچ نسخه کافه‌بازاری ثبت نشده است.</td></tr>';
      return;
    }

    tbody.innerHTML = allStoreReleasesData.map(sr => {
      const isActive = sr.is_active === 1;
      const isMandatory = sr.is_mandatory === 1;
      const isBeta = sr.channel === 'beta';
      const rowClass = isActive ? 'bg-blue-50/40 font-semibold' : 'hover:bg-slate-50';

      return `
        <tr class="${rowClass} transition-colors">
          <td class="py-3 px-3">
            <div class="flex flex-col">
              <span class="font-bold text-slate-900 font-mono text-sm" dir="ltr">v${escapeHtml(sr.version_string)}</span>
              <span class="text-[10px] text-slate-500 font-mono" dir="ltr">Build ${sr.build_number}</span>
            </div>
          </td>
          <td class="py-3 px-3 text-center">${getChannelBadge(sr.channel)}</td>
          <td class="py-3 px-3 text-center">
            <button onclick="toggleStoreActive(${sr.id}, this)" class="px-2.5 py-0.5 rounded text-[11px] font-bold border transition-colors ${isActive ? 'bg-emerald-100 text-emerald-800 border-emerald-200' : 'bg-slate-100 text-slate-500 border-slate-200'}">
              ${isActive ? 'فعال' : 'غیرفعال'}
            </button>
          </td>
          <td class="py-3 px-3 text-center">
            <button onclick="toggleStoreMandatory(${sr.id}, this)" class="px-2.5 py-0.5 rounded text-[11px] font-bold border transition-colors ${isMandatory ? 'bg-red-100 text-red-700 border-red-200' : 'bg-slate-100 text-slate-600 border-slate-200'}">
              ${isMandatory ? 'اجباری (بدون بعداً)' : 'اختیاری'}
            </button>
          </td>
          <td class="py-3 px-3">
            <div class="text-xs text-slate-700 truncate max-w-xs" title="${escapeHtml(sr.release_notes || '')}">${escapeHtml(sr.release_notes || 'پیام پیش‌فرض کافه‌بازار')}</div>
            <div class="text-[10px] font-mono text-slate-400 truncate max-w-xs" dir="ltr">${escapeHtml(sr.store_url)}</div>
          </td>
          <td class="py-3 px-3 text-center font-mono text-slate-700">${sr.patches_count || 0}</td>
          <td class="py-3 px-3 text-left whitespace-nowrap" dir="ltr">
            <div class="flex items-center justify-end gap-1.5">
              ${isBeta ? `
                <button onclick="promoteStoreRelease(${sr.id}, '${escapeHtml(sr.version_string)}', this)" class="h-7 px-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold">
                  انتشار در Stable
                </button>
              ` : ''}
              <button onclick="openStoreReleaseModal(${sr.id})" class="h-7 px-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 rounded-lg text-xs font-semibold">
                ویرایش
              </button>
              <button onclick="deleteStoreRelease(${sr.id}, '${escapeHtml(sr.release_name)}', this)" class="h-7 px-2 bg-white hover:bg-red-50 text-slate-500 hover:text-red-600 border border-slate-200 rounded-lg text-xs">
                حذف
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="7" class="text-center py-6 text-red-600">خطا: ${escapeHtml(e.message)}</td></tr>`;
  } finally {
    if (btn) setButtonBusy(btn, false);
  }
}

function openStoreReleaseModal(storeId = null) {
  const modal = document.getElementById('store-release-modal');
  const titleEl = document.getElementById('store-modal-title');
  const app = getCurrentAppObject();
  const pkg = (app && app.package_name) || 'com.qurantafakor.app';

  const existing = storeId ? allStoreReleasesData.find(r => r.id === storeId) : null;
  document.getElementById('input-store-id').value = existing ? existing.id : '';
  document.getElementById('input-store-version').value = existing ? existing.version_string : '';
  document.getElementById('input-store-build').value = existing ? existing.build_number : '';
  document.getElementById('input-store-channel').value = existing ? existing.channel : 'beta';
  document.getElementById('input-store-mandatory').checked = existing ? existing.is_mandatory === 1 : false;
  document.getElementById('input-store-active').checked = existing ? existing.is_active === 1 : true;
  document.getElementById('input-store-notes').value = existing ? (existing.release_notes || '') : '';
  document.getElementById('input-store-url').value = existing ? existing.store_url : `bazaar://details?id=${pkg}`;
  document.getElementById('input-store-web-url').value = existing ? existing.store_web_url : `https://cafebazaar.ir/app/${pkg}`;
  if (titleEl) titleEl.textContent = existing ? `ویرایش نسخه کافه‌بازار (${existing.release_name})` : 'ثبت نسخه جدید کافه‌بازار';
  modal.classList.remove('hidden');
}

function closeStoreReleaseModal() {
  document.getElementById('store-release-modal').classList.add('hidden');
}

async function submitStoreRelease(e) {
  e.preventDefault();
  const btn = document.getElementById('btn-submit-store-release');
  const storeIdVal = document.getElementById('input-store-id').value;
  const payload = {
    id: storeIdVal ? parseInt(storeIdVal, 10) : null,
    app_id: currentAppId,
    version_string: document.getElementById('input-store-version').value.trim(),
    build_number: parseInt(document.getElementById('input-store-build').value, 10),
    channel: document.getElementById('input-store-channel').value,
    is_mandatory: document.getElementById('input-store-mandatory').checked,
    is_active: document.getElementById('input-store-active').checked,
    release_notes: document.getElementById('input-store-notes').value,
    store_url: document.getElementById('input-store-url').value.trim(),
    store_web_url: document.getElementById('input-store-web-url').value.trim(),
  };
  const res = await postJsonAction(`${BASE_PATH}/api/store_releases`, payload, btn, 'در حال ذخیره...');
  if (res) {
    setButtonBusy(btn, false);
    closeStoreReleaseModal();
    showToast(`نسخه استور ${res.release_name} (${res.channel}) ذخیره شد.`, 'success');
    await loadApps();
  }
}

async function promoteStoreRelease(storeId, versionStr, btn) {
  const ok = await confirmAction(
    'انتشار اعلان کافه‌بازار در Stable',
    `اعلان کافه‌بازار برای نسخه v${versionStr} در کانال Stable فعال می‌شود تا کاربران قدیمی به کافه‌بازار هدایت شوند. ادامه می‌دهید؟`,
    false
  );
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/store_releases/promote`, { app_id: currentAppId, store_id: storeId }, btn, 'در حال انتشار...');
  if (res) {
    showToast(`نسخه کافه‌بازار ${res.release_name} در Stable منتشر شد!`, 'success');
    await loadApps();
  }
}

async function toggleStoreActive(storeId, btn) {
  const res = await postJsonAction(`${BASE_PATH}/api/store_releases/toggle_active`, { store_id: storeId }, btn, '...');
  if (res) {
    showToast(res.is_active ? 'نسخه کافه‌بازار فعال شد.' : 'نسخه کافه‌بازار غیرفعال شد.', 'info');
    await loadApps();
  }
}

async function toggleStoreMandatory(storeId, btn) {
  const res = await postJsonAction(`${BASE_PATH}/api/store_releases/toggle_mandatory`, { store_id: storeId }, btn, '...');
  if (res) {
    showToast(res.is_mandatory ? 'آپدیت کافه‌بازار اجباری شد.' : 'آپدیت کافه‌بازار اختیاری شد.', 'info');
    await loadApps();
  }
}

async function deleteStoreRelease(storeId, relName, btn) {
  const ok = await confirmAction('حذف نسخه کافه‌بازار', `آیا از حذف نسخه ${relName} اطمینان دارید؟`, true);
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/store_releases/delete`, { store_id: storeId }, btn, '...');
  if (res) {
    showToast('نسخه کافه‌بازار حذف شد.', 'info');
    await loadApps();
  }
}

// ==================== BETA-ONLY DIRECT APK RELEASES (STAKEHOLDER) ====================
function copyRawUrl(relUrl, btn) {
  const fullUrl = relUrl.startsWith('http') ? relUrl : (window.location.origin + relUrl);
  navigator.clipboard.writeText(fullUrl).then(() => {
    showToast('لینک مستقیم دانلود APK در حافظه کپی شد.', 'success');
    if (btn) {
      const orig = btn.textContent;
      btn.textContent = 'کپی شد';
      setTimeout(() => { btn.textContent = orig; }, 2000);
    }
  }).catch(() => {
    prompt('لینک را کپی کنید:', fullUrl);
  });
}

async function loadBetaApkReleases(btn = null) {
  const tbody = document.getElementById('beta-apk-table-body');
  if (btn) setButtonBusy(btn, true, '...');
  if (!currentAppId) {
    allBetaReleasesData = [];
    if (tbody) tbody.innerHTML = '<tr><td colspan="6" class="text-center py-8 text-slate-400">ابتدا یک برنامه انتخاب کنید.</td></tr>';
    updateDashboardChannelCards();
    if (btn) setButtonBusy(btn, false);
    return;
  }

  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases?app_id=${encodeURIComponent(currentAppId)}`);
    const data = await res.json();
    allBetaReleasesData = Array.isArray(data) ? data : (data.releases || []);
    updateDashboardChannelCards();

    const countEl = document.getElementById('table-beta-apk-count');
    if (countEl) countEl.textContent = `${allBetaReleasesData.length} نسخه`;
    if (!tbody) return;

    if (allBetaReleasesData.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" class="text-center py-8 text-slate-400">هیچ فایل APK مخصوص کارفرما (Beta) آپلود نشده است.</td></tr>';
      return;
    }

    tbody.innerHTML = allBetaReleasesData.map(r => {
      const isActive = r.is_active === 1;
      const isForce = r.is_force === 1;
      const rowClass = isActive ? 'bg-blue-50/40 font-semibold' : 'hover:bg-slate-50';
      const statusBadge = isActive
        ? '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">فعال در Beta</span>'
        : '<span class="px-2 py-0.5 rounded text-[10px] text-slate-500 bg-slate-100 border border-slate-200">غیرفعال / آرشیو</span>';

      return `
        <tr class="${rowClass} transition-colors">
          <td class="py-3 px-3">
            <div class="flex flex-col">
              <span class="font-bold text-slate-900 font-mono text-sm" dir="ltr">v${escapeHtml(r.version_name)}</span>
              <span class="text-[10px] text-slate-500 font-mono" dir="ltr">Build ${r.version_code}</span>
            </div>
          </td>
          <td class="py-3 px-3 text-center">${statusBadge}</td>
          <td class="py-3 px-3 text-center">
            <button onclick="toggleForceBetaApk(${r.id}, this)" class="px-2 py-0.5 rounded text-[11px] font-bold border transition-colors ${isForce ? 'bg-red-100 text-red-700 border-red-200' : 'bg-slate-100 text-slate-600 border-slate-200'}">
              ${isForce ? 'اجباری' : 'اختیاری'}
            </button>
          </td>
          <td class="py-3 px-3 text-center font-mono text-xs">
            <div class="font-bold text-slate-800" dir="ltr">${escapeHtml(r.formatted_size)}</div>
            <div class="text-[10px] text-slate-500">${r.download_count || 0} دانلود</div>
          </td>
          <td class="py-3 px-3">
            <span class="text-[10px] text-slate-400 font-mono block" dir="ltr">${escapeHtml(r.created_at)}</span>
            <span class="text-xs text-slate-700 truncate max-w-xs block" title="${escapeHtml(r.release_notes || '')}">${escapeHtml(r.release_notes || '-')}</span>
          </td>
          <td class="py-3 px-3 text-left whitespace-nowrap" dir="ltr">
            <div class="flex items-center justify-end gap-1.5">
              ${r.download_url ? `
                <button onclick="copyRawUrl('${escapeHtml(r.download_url)}', this)" class="h-7 px-2.5 bg-blue-50 hover:bg-blue-100 text-blue-700 border border-blue-200 rounded-lg text-xs font-bold">
                  کپی لینک
                </button>
                <a href="${escapeHtml(r.download_url)}" target="_blank" class="h-7 px-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 rounded-lg text-xs font-bold inline-flex items-center">
                  دانلود
                </a>
              ` : ''}
              ${isActive ? `
                <button onclick="deactivateBetaApk(this)" class="h-7 px-2.5 bg-amber-50 hover:bg-amber-100 text-amber-800 border border-amber-200 rounded-lg text-xs font-bold">
                  لغو انتشار
                </button>
              ` : `
                <button onclick="activateBetaApk(${r.id}, '${escapeHtml(r.version_name)}', this)" class="h-7 px-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold">
                  فعال در Beta
                </button>
              `}
              <button onclick="deleteBetaApk(${r.id}, '${escapeHtml(r.version_name)}', this)" class="h-7 px-2 bg-white hover:bg-red-50 text-slate-500 hover:text-red-600 border border-slate-200 rounded-lg text-xs">
                حذف
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="6" class="text-center py-6 text-red-600">خطا: ${escapeHtml(e.message)}</td></tr>`;
  } finally {
    if (btn) setButtonBusy(btn, false);
  }
}

async function activateBetaApk(releaseId, versionName, btn) {
  const ok = await confirmAction('فعال‌سازی APK بتا برای کارفرما', `آیا فایل APK نسخه v${versionName} در کانال Beta فعال شود؟ (کاربران عادی تحت تأثیر قرار نمی‌گیرند)`, false);
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/releases/activate`, { app_id: currentAppId, release_id: releaseId, channel: 'beta' }, btn, 'در حال فعال‌سازی...');
  if (res) {
    showToast(`فایل APK v${versionName} در کانال Beta فعال شد.`, 'success');
    await loadApps();
  }
}

async function deactivateBetaApk(btn) {
  const ok = await confirmAction('لغو فایل APK بتا', 'انتشار مستقیم APK برای کارفرما غیرفعال می‌شود و دیگر داخل اپ بتا نمایش داده نمی‌شود. ادامه می‌دهید؟', false);
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/releases/activate`, { app_id: currentAppId, release_id: 0, channel: 'beta' }, btn, 'در حال لغو...');
  if (res) {
    showToast('فایل APK کانال Beta غیرفعال شد.', 'info');
    await loadApps();
  }
}

async function toggleForceBetaApk(releaseId, btn) {
  const res = await postJsonAction(`${BASE_PATH}/api/releases/toggle_force`, { release_id: releaseId }, btn, '...');
  if (res) {
    showToast('سیاست فایل APK بتا به‌روزرسانی شد.', 'info');
    await loadBetaApkReleases();
  }
}

async function deleteBetaApk(releaseId, versionName, btn) {
  const ok = await confirmAction('حذف دائمی فایل APK بتا', `آیا از حذف دائمی فایل APK v${versionName} از سرور اطمینان دارید؟`, true);
  if (!ok) return;
  const res = await postJsonAction(`${BASE_PATH}/api/releases/delete`, { release_id: releaseId }, btn, '...');
  if (res) {
    showToast('فایل APK بتا حذف شد.', 'info');
    await loadApps();
  }
}

// ==================== TELEMETRY & LIVE SIMULATOR ====================
function renderReportRows(rows) {
  if (!rows || rows.length === 0) {
    return '<tr><td colspan="5" class="text-center py-4 text-slate-400">هنوز گزارشی ثبت نشده است.</td></tr>';
  }
  return rows.map(r => {
    const evtClass = r.event === 'SUCCESS'
      ? 'text-emerald-700'
      : r.event === 'ROLLBACK_TRIGGERED'
        ? 'text-amber-700'
        : 'text-red-600';
    return `
      <tr>
        <td class="py-2 px-3 font-mono font-bold text-slate-800" dir="ltr">${escapeHtml(r.patch_version || '-')}</td>
        <td class="py-2 px-3 font-mono font-bold ${evtClass}">${escapeHtml(r.event)}</td>
        <td class="py-2 px-3 text-center font-mono">${r.duration_ms !== null && r.duration_ms !== undefined ? r.duration_ms : '-'}</td>
        <td class="py-2 px-3 font-mono text-slate-500" dir="ltr">${escapeHtml(r.device_id || '-')}</td>
        <td class="py-2 px-3 text-slate-500 font-mono" dir="ltr">${escapeHtml(r.created_at)}</td>
      </tr>
    `;
  }).join('');
}

async function loadTelemetry(btn = null) {
  const elTotal = document.getElementById('tel-total');
  const elDevices = document.getElementById('tel-devices');
  const elSuccess = document.getElementById('tel-success');
  const elRate = document.getElementById('tel-rate');
  const elFailed = document.getElementById('tel-failed');
  const elRollback = document.getElementById('tel-rollback');
  const elAvgMs = document.getElementById('tel-avg-ms');
  const recentTbody = document.getElementById('telemetry-recent-table');
  const verTbody = document.getElementById('telemetry-version-table');
  const fullTbody = document.getElementById('telemetry-full-table');

  if (btn) setButtonBusy(btn, true, '...');
  if (!currentAppId) {
    if (elTotal) elTotal.textContent = '0';
    if (elSuccess) elSuccess.textContent = '0';
    if (elFailed) elFailed.textContent = '0';
    if (elRollback) elRollback.textContent = '0';
    if (recentTbody) recentTbody.innerHTML = renderReportRows([]);
    if (fullTbody) fullTbody.innerHTML = renderReportRows([]);
    if (btn) setButtonBusy(btn, false);
    return;
  }

  const fVer = document.getElementById('tel-filter-version')?.value || 'all';
  const fEvt = document.getElementById('tel-filter-event')?.value || 'all';

  try {
    const qs = new URLSearchParams({ app_id: currentAppId, limit: '30', patch_version: fVer, event: fEvt });
    const res = await apiFetch(`${BASE_PATH}/api/telemetry?${qs.toString()}`);
    const data = await res.json();

    if (elTotal) elTotal.textContent = data.total_reports ?? 0;
    if (elDevices) elDevices.textContent = `(${data.unique_devices ?? 0} دستگاه)`;
    if (elSuccess) elSuccess.textContent = data.success_count ?? 0;
    if (elRate) elRate.textContent = `${data.success_rate ?? 0}%`;
    if (elFailed) elFailed.textContent = data.failure_count ?? 0;
    if (elRollback) elRollback.textContent = data.rollback_count ?? 0;
    if (elAvgMs) elAvgMs.textContent = data.avg_duration_ms ? `${data.avg_duration_ms} ms` : '';

    const rows = data.recent_reports || [];
    if (recentTbody) recentTbody.innerHTML = renderReportRows(rows.slice(0, 8));
    if (fullTbody) fullTbody.innerHTML = renderReportRows(rows);

    const byVer = data.by_version || [];
    const filterVerEl = document.getElementById('tel-filter-version');
    if (filterVerEl) {
      const prev = filterVerEl.value;
      const optionsHtml = ['<option value="all">همه نسخه‌ها</option>'].concat(
        byVer.map(v => `<option value="${escapeHtml(v.patch_version)}">v${escapeHtml(v.patch_version)}</option>`)
      ).join('');
      filterVerEl.innerHTML = optionsHtml;
      if ([...filterVerEl.options].some(o => o.value === prev)) {
        filterVerEl.value = prev;
      }
    }

    if (verTbody) {
      if (byVer.length === 0) {
        verTbody.innerHTML = '<tr><td colspan="7" class="text-center py-6 text-slate-400">هنوز گزارشی ثبت نشده است.</td></tr>';
      } else {
        verTbody.innerHTML = byVer.map(v => `
          <tr class="hover:bg-slate-50/70">
            <td class="py-2 px-3 font-mono font-bold text-blue-600" dir="ltr">v${escapeHtml(v.patch_version)}</td>
            <td class="py-2 px-3 text-center font-mono">${v.total}</td>
            <td class="py-2 px-3 text-center font-mono font-bold text-emerald-700">${v.success}</td>
            <td class="py-2 px-3 text-center font-mono ${v.failed > 0 ? 'font-bold text-red-600' : 'text-slate-500'}">${v.failed}</td>
            <td class="py-2 px-3 text-center font-mono ${v.rollback > 0 ? 'font-bold text-amber-700' : 'text-slate-500'}">${v.rollback}</td>
            <td class="py-2 px-3 text-center font-mono font-bold">${v.success_rate}%</td>
            <td class="py-2 px-3 text-center font-mono text-slate-600">${v.avg_duration_ms ? v.avg_duration_ms + ' ms' : '-'}</td>
          </tr>
        `).join('');
      }
    }
  } catch (e) {
    console.error('loadTelemetry error:', e);
  } finally {
    if (btn) setButtonBusy(btn, false);
  }
}

async function runOtaSimulator(btn) {
  const payload = {
    app_id: currentAppId || 'quran_tafakor',
    channel: document.getElementById('sim-channel')?.value || 'stable',
    abi: document.getElementById('sim-abi')?.value || 'arm64-v8a',
    base_build_number: parseInt(document.getElementById('sim-build')?.value || '7', 10),
    current_patch_version: (document.getElementById('sim-patch')?.value || '').trim(),
  };
  const data = await postJsonAction(`${BASE_PATH}/api/simulate`, payload, btn, 'در حال تست...');
  if (!data) return;
  setButtonBusy(btn, false);

  const box = document.getElementById('sim-result-box');
  const badge = document.getElementById('sim-status-badge');
  const jsonEl = document.getElementById('sim-json-output');
  const r = data.response || {};
  const st = r.status || (r.should_rollback ? 'ROLLBACK' : 'UNKNOWN');

  if (badge) {
    badge.textContent = st;
    if (st === 'PATCH_AVAILABLE') {
      badge.className = 'px-2.5 py-0.5 rounded font-mono font-bold bg-emerald-100 text-emerald-800 border border-emerald-200';
    } else if (st === 'STORE_UPDATE_REQUIRED') {
      badge.className = 'px-2.5 py-0.5 rounded font-mono font-bold bg-amber-100 text-amber-800 border border-amber-200';
    } else if (st === 'ROLLBACK') {
      badge.className = 'px-2.5 py-0.5 rounded font-mono font-bold bg-red-100 text-red-700 border border-red-200';
    } else {
      badge.className = 'px-2.5 py-0.5 rounded font-mono font-bold bg-slate-100 text-slate-700 border border-slate-200';
    }
  }
  if (jsonEl) jsonEl.textContent = JSON.stringify(r, null, 2);
  if (box) box.classList.remove('hidden');
}

// ==================== APPS MANAGEMENT ====================
function resolveAppIcon(app) {
  if (!app) return '';
  return app.icon_url || '';
}

function renderAppsCards() {
  const grid = document.getElementById('apps-cards-grid');
  if (!grid) return;
  const addCardHtml = `
    <div onclick="openNewAppModal()" class="border-2 border-dashed border-slate-200 hover:border-blue-500 rounded-2xl p-6 flex flex-col items-center justify-center text-center cursor-pointer transition-all min-h-[200px]">
      <span class="text-sm font-bold text-slate-800">+ ثبت برنامه جدید</span>
    </div>
  `;
  if (!appsList || appsList.length === 0) {
    grid.innerHTML = addCardHtml;
    return;
  }

  const cardsHtml = appsList.map((a, idx) => {
    const isCurrent = a.app_id === currentAppId;
    const stableText = a.active_version ? `v${escapeHtml(a.active_version)}` : 'خام استور';
    const betaText = a.active_beta_version ? `v${escapeHtml(a.active_beta_version)}` : '-';
    const cardBorder = isCurrent ? 'border-2 border-emerald-500 shadow-md' : 'border border-slate-200 hover:border-slate-300';
    const iconSrc = resolveAppIcon(a);
    const avatarHtml = iconSrc
      ? `<div class="w-10 h-10 rounded-xl overflow-hidden shrink-0 border border-slate-200"><img src="${escapeHtml(iconSrc)}" alt="${escapeHtml(a.name)}" class="app-icon-img"></div>`
      : `<div class="w-10 h-10 rounded-xl bg-blue-600 text-white font-black flex items-center justify-center text-xs shrink-0">${escapeHtml(a.name.substring(0, 2))}</div>`;

    return `
      <div class="bg-white rounded-2xl p-5 ${cardBorder} flex flex-col justify-between transition-all">
        <div>
          <div class="flex items-center justify-between pb-3 border-b border-slate-100 mb-3">
            <div class="flex items-center gap-3">
              ${avatarHtml}
              <div>
                <h3 class="text-sm font-bold text-slate-900">${escapeHtml(a.name)}</h3>
                <span class="text-[11px] font-mono text-slate-400 block" dir="ltr">${escapeHtml(a.package_name)}</span>
              </div>
            </div>
            <div class="flex items-center gap-1">
              <button class="px-2 py-1 text-xs text-slate-500 hover:text-blue-600 hover:bg-blue-50 rounded" onclick="openEditAppModalByIndex(${idx})">ویرایش</button>
              <button class="px-2 py-1 text-xs text-slate-500 hover:text-red-600 hover:bg-red-50 rounded" onclick="deleteAppByIndex(${idx})">حذف</button>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2 text-xs bg-slate-50 p-3 rounded-xl border border-slate-100 mb-4">
            <div>
              <span class="text-slate-400 block text-[10px]">App ID:</span>
              <span class="font-mono text-blue-600 font-bold" dir="ltr">${escapeHtml(a.app_id)}</span>
            </div>
            <div>
              <span class="text-slate-400 block text-[10px]">پچ / کافه‌بازار:</span>
              <span class="font-bold text-slate-800">${a.total_patches || 0} / ${a.total_store_releases || 0}</span>
            </div>
            <div>
              <span class="text-slate-400 block text-[10px]">Stable:</span>
              <span class="font-mono font-bold text-emerald-700" dir="ltr">${stableText}</span>
            </div>
            <div>
              <span class="text-slate-400 block text-[10px]">Beta:</span>
              <span class="font-mono font-bold text-amber-700" dir="ltr">${betaText}</span>
            </div>
          </div>
        </div>

        <div class="pt-3 border-t border-slate-100 flex items-center justify-between">
          <span class="text-[10px] text-slate-400 font-mono" dir="ltr">${escapeHtml(a.created_at)}</span>
          ${!isCurrent ? `
            <button onclick="selectAppByIndex(${idx}); switchView('dashboard');" class="h-8 px-3.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold">
              انتخاب برنامه
            </button>
          ` : '<span class="text-xs font-bold text-emerald-700">برنامه فعال</span>'}
        </div>
      </div>
    `;
  }).join('');
  grid.innerHTML = cardsHtml + addCardHtml;
}

function openAppModal() {
  const modal = document.getElementById('app-switcher-modal');
  const list = document.getElementById('modal-apps-list');
  if (!appsList || appsList.length === 0) {
    list.innerHTML = '<div class="text-center py-6 text-slate-400 text-xs">هیچ برنامه‌ای ثبت نشده است.</div>';
    modal.classList.remove('hidden');
    return;
  }
  list.innerHTML = appsList.map((a, idx) => {
    const isCurrent = a.app_id === currentAppId;
    const border = isCurrent ? 'border-emerald-500 bg-emerald-50/50' : 'border-slate-200 hover:bg-slate-50';
    const vText = a.active_version ? `v${escapeHtml(a.active_version)}` : 'بدون پچ';
    return `
      <div class="flex items-center justify-between p-3 rounded-xl border ${border} cursor-pointer transition-all" onclick="selectAppByIndex(${idx})">
        <div>
          <div class="text-xs font-bold text-slate-900">${escapeHtml(a.name)}</div>
          <div class="font-mono text-[11px] text-slate-500" dir="ltr">${escapeHtml(a.package_name)}</div>
        </div>
        <div class="flex items-center gap-2">
          <span class="text-[11px] text-slate-500 font-mono">${vText}</span>
          ${isCurrent ? '<span class="text-[11px] font-bold text-emerald-700 bg-emerald-100 px-2 py-0.5 rounded">فعال</span>' : ''}
        </div>
      </div>
    `;
  }).join('');
  modal.classList.remove('hidden');
}

function selectAppByIndex(idx) {
  const app = appsList[idx];
  if (app) selectApp(app.app_id);
}

function openEditAppModalByIndex(idx) {
  const app = appsList[idx];
  if (!app) return;
  document.getElementById('input-edit-app-id').value = app.app_id;
  document.getElementById('input-edit-app-name').value = app.name;
  document.getElementById('input-edit-app-pkg').value = app.package_name;
  document.getElementById('input-edit-app-desc').value = app.description || '';
  document.getElementById('edit-app-modal').classList.remove('hidden');
}

function deleteAppByIndex(idx) {
  const app = appsList[idx];
  if (app) deleteApp(app.app_id, app.name);
}

function closeAppModal() {
  document.getElementById('app-switcher-modal').classList.add('hidden');
}

function selectApp(appId) {
  currentAppId = appId;
  cliVersionTouched = false;
  closeAppModal();
  renderCurrentAppHeader();
  loadPatches();
  loadStoreReleases();
  loadBetaApkReleases();
  loadTelemetry();
  renderAppsCards();
  showToast(`برنامه فعال به ${appId} تغییر یافت.`, 'info');
}

function openNewAppModal() {
  document.getElementById('new-app-modal').classList.remove('hidden');
}

function closeNewAppModal() {
  document.getElementById('new-app-modal').classList.add('hidden');
}

function handleNewAppIconSelect(input) {
  if (input.files && input.files[0]) {
    const reader = new FileReader();
    reader.onload = function (e) {
      document.getElementById('new-app-icon-preview').innerHTML = `<img src="${e.target.result}" class="w-full h-full object-cover">`;
    };
    reader.readAsDataURL(input.files[0]);
  }
}

async function submitNewApp(e) {
  e.preventDefault();
  const appId = document.getElementById('input-new-app-id').value.trim();
  const name = document.getElementById('input-new-app-name').value.trim();
  const pkg = document.getElementById('input-new-app-pkg').value.trim();
  const desc = document.getElementById('input-new-app-desc').value.trim();
  const iconInput = document.getElementById('input-new-app-icon');
  const iconFile = iconInput.files && iconInput.files[0];

  if (!appId || !name || !pkg) {
    showToast('لطفاً فیلدهای الزامی را پر کنید.', 'error');
    return;
  }

  try {
    const formData = new FormData();
    formData.append('app_id', appId);
    formData.append('name', name);
    formData.append('package_name', pkg);
    formData.append('description', desc);
    if (iconFile) formData.append('icon', iconFile);

    const res = await apiFetch(`${BASE_PATH}/api/apps`, { method: 'POST', body: formData });
    const data = await parseJsonResponse(res);
    if (data.ok) {
      showToast(`برنامه ${name} با موفقیت افزوده شد.`, 'success');
      closeNewAppModal();
      currentAppId = appId;
      document.getElementById('input-new-app-id').value = '';
      document.getElementById('input-new-app-name').value = '';
      document.getElementById('input-new-app-pkg').value = '';
      document.getElementById('input-new-app-desc').value = '';
      document.getElementById('input-new-app-icon').value = '';
      document.getElementById('new-app-icon-preview').textContent = 'آیکون';
      await loadApps();
      switchView('apps');
    } else {
      showToast('خطا: ' + (data.error || 'ناشناخته'), 'error');
    }
  } catch (err) {
    showToast('خطا در ثبت برنامه: ' + err.message, 'error');
  }
}

function closeEditAppModal() {
  document.getElementById('edit-app-modal').classList.add('hidden');
}

async function submitEditApp(e) {
  e.preventDefault();
  const appId = document.getElementById('input-edit-app-id').value;
  const name = document.getElementById('input-edit-app-name').value.trim();
  const pkg = document.getElementById('input-edit-app-pkg').value.trim();
  const desc = document.getElementById('input-edit-app-desc').value.trim();

  const data = await postJsonAction(`${BASE_PATH}/api/apps/update`, { app_id: appId, name, package_name: pkg, description: desc });
  if (data) {
    showToast('تغییرات برنامه با موفقیت ذخیره شد.', 'success');
    closeEditAppModal();
    await loadApps();
  }
}

async function deleteApp(appId, appName) {
  const ok = await confirmAction('حذف دائمی برنامه', `آیا از حذف دائمی برنامه «${appName || appId}» اطمینان دارید؟`, true);
  if (!ok) return;
  const data = await postJsonAction(`${BASE_PATH}/api/apps/delete`, { app_id: appId });
  if (data) {
    showToast(`برنامه ${appName || appId} حذف گردید.`, 'info');
    if (currentAppId === appId) currentAppId = '';
    await loadApps();
  }
}

function copyCliText(elementId, btn) {
  const el = document.getElementById(elementId);
  if (!el) return;
  const cmd = el.textContent.trim();
  navigator.clipboard.writeText(cmd).then(() => {
    showToast('دستور در حافظه کپی شد.', 'success');
    if (btn) {
      const orig = btn.textContent;
      btn.textContent = 'کپی شد';
      setTimeout(() => { btn.textContent = orig; }, 2000);
    }
  }).catch(() => {
    prompt('دستور را کپی کنید:', cmd);
  });
}
