const BASE_PATH = (window.OTA_CONFIG && typeof window.OTA_CONFIG.basePath === 'string')
  ? window.OTA_CONFIG.basePath
  : '/ota';

let currentAppId = (window.OTA_CONFIG && window.OTA_CONFIG.currentAppId)
  ? window.OTA_CONFIG.currentAppId
  : '';
let appsList = [];
let allPatchesData = [];
let allReleasesData = [];

const VIEWS = {
  dashboard: { title: 'داشبورد', pageTitle: 'داشبورد' },
  rollback: { title: 'پچ‌ها (OTA)', pageTitle: 'پچ‌ها' },
  releases: { title: 'نسخه‌های APK', pageTitle: 'نسخه‌های APK' },
  publisher: { title: 'اسکریپت‌های CLI', pageTitle: 'اسکریپت‌های CLI' },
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

function switchView(viewName, updateHistory = true) {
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
  } else if (viewName === 'releases') {
    loadReleases();
  } else if (viewName === 'apps') {
    renderAppsCards();
  } else if (viewName === 'dashboard') {
    loadTelemetry();
  }
}

function resolveInitialView() {
  const hash = window.location.hash.replace('#', '').trim();
  if (hash && VIEWS[hash]) return hash;

  const pathSegments = window.location.pathname.split('/').filter(Boolean);
  const last = pathSegments.length > 0 ? pathSegments[pathSegments.length - 1] : '';
  if (last === 'cli') return 'publisher';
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
  loadApps();
  const initView = resolveInitialView();
  switchView(initView, false);

  window.addEventListener('hashchange', () => {
    const h = window.location.hash.replace('#', '').trim();
    if (h && VIEWS[h]) {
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
    await Promise.all([loadPatches(), loadReleases(), loadTelemetry()]);
    renderAppsCards();
  } catch (e) {
    showToast('خطا در دریافت لیست برنامه‌ها: ' + e.message, 'error');
  }
}

function resolveAppIcon(app) {
  if (!app) return '';
  return app.icon_url || '';
}

function renderCurrentAppHeader() {
  const app = appsList.find(a => a.app_id === currentAppId) || (appsList.length > 0 ? appsList[0] : null);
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

function updateCliCommands() {
  const appId = currentAppId || 'quran_tafakor';
  const serverUrl = (window.OTA_CONFIG && window.OTA_CONFIG.publicBaseUrl) || window.location.origin;
  const map = {
    'cli-patch-beta': `python tool/publish_patch.py --app-id ${appId} --version 1.0.2 --channel beta --notes "تغییرات نسخه جدید" --server ${serverUrl} --api-key <OTA_API_KEY>`,
    'cli-patch-stable': `python tool/publish_patch.py --app-id ${appId} --version 1.0.2 --channel stable --notes "تغییرات نسخه جدید" --server ${serverUrl} --api-key <OTA_API_KEY>`,
    'cli-apk-beta': `python tool/upload_apk_release.py --app-id ${appId} --version 1.0.2 --code 8 --channel beta --notes "نسخه جدید" --server ${serverUrl} --api-key <OTA_API_KEY>`,
    'cli-apk-stable': `python tool/upload_apk_release.py --app-id ${appId} --version 1.0.2 --code 8 --channel stable --notes "نسخه جدید" --server ${serverUrl} --api-key <OTA_API_KEY>`
  };
  Object.entries(map).forEach(([id, cmd]) => {
    const el = document.getElementById(id);
    if (el) el.textContent = cmd;
  });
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

function getAbiLabel(abi) {
  if (abi === 'arm64-v8a') return 'arm64-v8a';
  if (abi === 'x86_64') return 'x86_64';
  if (abi === 'armeabi-v7a') return 'armeabi-v7a';
  return 'Multi-ABI';
}

function updateDashboardChannelCards() {
  const stablePatch = allPatchesData.find(p => p.is_active === 1 && p.channel === 'stable');
  const betaPatch = allPatchesData.find(p => p.is_active === 1 && p.channel === 'beta');
  const stableRel = allReleasesData.find(r => r.is_active === 1 && r.channel === 'stable');
  const betaRel = allReleasesData.find(r => r.is_active === 1 && r.channel === 'beta');

  const spEl = document.getElementById('stable-patch-version');
  const spMeta = document.getElementById('stable-patch-meta');
  const srEl = document.getElementById('stable-release-version');
  const btnRollbackStable = document.getElementById('btn-rollback-stable-store');

  if (spEl) spEl.textContent = stablePatch ? `v${stablePatch.version}` : 'نسخه خام استور';
  if (spMeta) {
    spMeta.textContent = stablePatch
      ? `بیلد ${stablePatch.target_version_code} — ${stablePatch.is_force ? 'اجباری' : 'اختیاری'} (${stablePatch.download_count || 0} دانلود)`
      : '-';
  }
  if (srEl) {
    srEl.textContent = stableRel ? `v${stableRel.version_name} (Build ${stableRel.version_code})` : '-';
  }
  if (btnRollbackStable) {
    btnRollbackStable.classList.toggle('hidden', !stablePatch);
  }

  const bpEl = document.getElementById('beta-patch-version');
  const bpMeta = document.getElementById('beta-patch-meta');
  const brEl = document.getElementById('beta-release-version');
  const btnPromotePatch = document.getElementById('btn-promote-beta-patch');
  const btnPromoteRel = document.getElementById('btn-promote-beta-release');
  const btnRollbackBeta = document.getElementById('btn-rollback-beta-store');

  if (bpEl) bpEl.textContent = betaPatch ? `v${betaPatch.version}` : 'همگام با Stable';
  if (bpMeta) {
    bpMeta.textContent = betaPatch
      ? `بیلد ${betaPatch.target_version_code} — ${betaPatch.download_count || 0} دانلود`
      : '-';
  }
  if (brEl) {
    brEl.textContent = betaRel ? `v${betaRel.version_name} (Build ${betaRel.version_code})` : '-';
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
  if (btnPromoteRel) {
    btnPromoteRel.classList.toggle('hidden', !betaRel);
    if (!betaRel) {
      setButtonBusy(btnPromoteRel, false);
    } else {
      btnPromoteRel.disabled = false;
      btnPromoteRel.style.opacity = '';
      btnPromoteRel.style.cursor = '';
      btnPromoteRel.textContent = 'انتشار APK در Stable';
    }
  }
  if (btnRollbackBeta) btnRollbackBeta.classList.toggle('hidden', !betaPatch);
}

function promoteActiveBetaPatch(btn) {
  const betaPatch = allPatchesData.find(p => p.is_active === 1 && p.channel === 'beta');
  if (!betaPatch) {
    showToast('پچ فعال در کانال Beta یافت نشد.', 'error');
    return;
  }
  promotePatch(betaPatch.id, betaPatch.version, btn);
}

function promoteActiveBetaRelease(btn) {
  const betaRel = allReleasesData.find(r => r.is_active === 1 && r.channel === 'beta');
  if (!betaRel) {
    showToast('نسخه APK فعال در کانال Beta یافت نشد.', 'error');
    return;
  }
  promoteRelease(betaRel.id, betaRel.version_name, btn);
}

function filterPatchesTable() {
  const q = (document.getElementById('search-patches')?.value || '').trim().toLowerCase();
  const ch = document.getElementById('filter-patch-channel')?.value || 'all';
  const filtered = allPatchesData.filter(p => {
    if (ch !== 'all' && p.channel !== ch) return false;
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
    const isActive = p.is_active === 1;
    const statusBadge = isActive
      ? '<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">فعال</span>'
      : '<span class="px-2 py-0.5 rounded text-[10px] text-slate-500 bg-slate-100 border border-slate-200">آرشیو</span>';
    const policyBadge = p.is_force === 1
      ? '<span class="text-red-600 font-bold">اجباری</span>'
      : '<span class="text-slate-500">اختیاری</span>';

    return `
      <tr class="hover:bg-slate-50/70 transition-colors">
        <td class="py-2.5 px-3 font-mono font-bold text-blue-600" dir="ltr">v${escapeHtml(p.version)}</td>
        <td class="py-2.5 px-3 text-center">${getChannelBadge(p.channel)}</td>
        <td class="py-2.5 px-3 text-center">${statusBadge}</td>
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
    const isActive = p.is_active === 1;
    const isForce = p.is_force === 1;
    const isBeta = p.channel === 'beta';
    const sizeKb = (p.size_bytes / 1024).toFixed(1);
    const rowClass = isActive ? 'bg-blue-50/40 font-semibold' : 'hover:bg-slate-50';

    const statusBadge = isActive
      ? '<span class="px-2 py-0.5 rounded text-[11px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">فعال</span>'
      : '<span class="px-2 py-0.5 rounded text-[11px] text-slate-500 bg-slate-100 border border-slate-200">آرشیو</span>';

    const tel = p.telemetry || { success: 0, failed: 0, rollback: 0 };
    const abiSummary = (p.artifacts && p.artifacts.length > 0)
      ? p.artifacts.map(a => a.abi).join(', ')
      : getAbiLabel(p.target_abi);

    return `
      <tr class="${rowClass} transition-colors">
        <td class="py-3 px-3">
          <div class="flex items-center gap-2">
            <span class="font-mono font-bold text-sm text-blue-600" dir="ltr">v${escapeHtml(p.version)}</span>
            ${getChannelBadge(p.channel)}
          </div>
        </td>
        <td class="py-3 px-3 text-center">${statusBadge}</td>
        <td class="py-3 px-3 text-center">
          <span class="font-mono text-slate-800 font-bold">بیلد ${p.target_version_code}</span>
          <span class="text-slate-400 text-[10px] block font-mono" dir="ltr">${escapeHtml(abiSummary)} (${sizeKb} KB)</span>
        </td>
        <td class="py-3 px-3 text-center">
          <button onclick="toggleForce(${p.id})" class="px-2 py-0.5 rounded text-[11px] font-bold border transition-colors ${isForce ? 'bg-red-100 text-red-700 border-red-200' : 'bg-slate-100 text-slate-600 border-slate-200 hover:bg-slate-200'}">
            ${isForce ? 'اجباری' : 'اختیاری'}
          </button>
        </td>
        <td class="py-3 px-3 text-center text-[11px] font-mono">
          <div class="text-slate-800 font-bold">${p.download_count || 0} دانلود</div>
          <div class="text-slate-500 text-[10px]">OK:${tel.success} | ERR:${tel.failed} | RB:${tel.rollback}</div>
        </td>
        <td class="py-3 px-3">
          <span class="text-slate-400 text-[10px] block font-mono" dir="ltr">${escapeHtml(p.created_at)}</span>
          <span class="text-slate-700 truncate max-w-xs block" title="${escapeHtml(p.release_notes || '')}">${escapeHtml(p.release_notes || '-')}</span>
        </td>
        <td class="py-3 px-3 text-left whitespace-nowrap" dir="ltr">
          <div class="flex items-center gap-1.5 justify-end">
            ${isBeta ? `
              <button class="h-7 px-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold transition-colors" onclick="promotePatchById(${p.id}, this)">
                انتشار در Stable
              </button>
            ` : ''}
            ${!isActive ? `
              <button class="h-7 px-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold transition-colors" onclick="activatePatch(${p.id})">
                فعال‌سازی
              </button>
            ` : ''}
            <button class="h-7 px-2 bg-white hover:bg-red-50 text-slate-500 hover:text-red-600 border border-slate-200 rounded-lg text-xs transition-colors" onclick="deletePatch(${p.id})">
              حذف
            </button>
          </div>
        </td>
      </tr>
    `;
  }).join('');
}

async function loadPatches() {
  const tbody = document.getElementById('patches-table-body');
  if (!currentAppId) {
    allPatchesData = [];
    if (tbody) tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">ابتدا یک برنامه ثبت یا انتخاب کنید.</td></tr>';
    renderDashboardRecentTable([]);
    updateDashboardChannelCards();
    const countEl = document.getElementById('table-patch-count');
    if (countEl) countEl.textContent = '0 نسخه';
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
  } catch (e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="7" class="text-center py-6 text-red-600">خطا در بارگذاری پچ‌ها: ${escapeHtml(e.message)}</td></tr>`;
  }
}

async function loadTelemetry() {
  const elTotal = document.getElementById('tel-total');
  const elSuccess = document.getElementById('tel-success');
  const elFailed = document.getElementById('tel-failed');
  const elRollback = document.getElementById('tel-rollback');
  const tbody = document.getElementById('telemetry-recent-table');

  if (!currentAppId) {
    if (elTotal) elTotal.textContent = '0';
    if (elSuccess) elSuccess.textContent = '0';
    if (elFailed) elFailed.textContent = '0';
    if (elRollback) elRollback.textContent = '0';
    if (tbody) tbody.innerHTML = '<tr><td colspan="5" class="text-center py-4 text-slate-400">هنوز گزارشی ثبت نشده است.</td></tr>';
    return;
  }
  try {
    const res = await apiFetch(`${BASE_PATH}/api/telemetry?app_id=${encodeURIComponent(currentAppId)}`);
    const data = await res.json();

    if (elTotal) elTotal.textContent = data.total_reports ?? 0;
    if (elSuccess) elSuccess.textContent = data.success_count ?? 0;
    if (elFailed) elFailed.textContent = data.failure_count ?? 0;
    if (elRollback) elRollback.textContent = data.rollback_count ?? 0;

    if (tbody) {
      const rows = data.recent_reports || [];
      if (rows.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" class="text-center py-4 text-slate-400">هنوز گزارشی ثبت نشده است.</td></tr>';
      } else {
        tbody.innerHTML = rows.map(r => {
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
    }
  } catch (e) {
    console.error('loadTelemetry error:', e);
  }
}

async function activatePatch(patchId) {
  if (!confirm('آیا از فعال‌سازی این نسخه پچ اطمینان دارید؟')) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches/activate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: currentAppId, patch_id: patchId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('پچ با موفقیت فعال شد.', 'success');
      await loadApps();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    showToast('خطا: ' + e.message, 'error');
  }
}

async function rollbackToStore(channel) {
  const label = channel === 'beta' ? 'Beta' : 'Stable';
  if (!confirm(`تمامی پچ‌های فعال کانال ${label} آرشیو می‌شوند و کلاینت‌ها به نسخه خام استور برمی‌گردند. ادامه می‌دهید؟`)) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches/activate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: currentAppId, patch_id: 0, channel })
    });
    const data = await res.json();
    if (data.ok) {
      showToast(`کانال ${label} به نسخه خام استور بازگردانده شد.`, 'success');
      await loadApps();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    showToast('خطا: ' + e.message, 'error');
  }
}

function promotePatchById(patchId, btn) {
  const p = allPatchesData.find(x => x.id === patchId);
  if (p) promotePatch(p.id, p.version, btn);
}

async function promotePatch(patchId, version, btn) {
  if (!confirm(`پچ v${version} به کانال Stable منتقل و برای همه کاربران عمومی فعال می‌شود. مطمئن هستید؟`)) return;
  setButtonBusy(btn, true, 'در حال تأیید و انتشار...');
  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches/promote`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: currentAppId, patch_id: patchId })
    });
    const data = await parseJsonResponse(res);
    if (data.ok) {
      if (btn) btn.textContent = 'منتشر شد در Stable';
      showToast(`پچ v${data.version} تأیید و در کانال Stable منتشر شد!`, 'success');
      await loadApps();
    } else {
      setButtonBusy(btn, false);
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    setButtonBusy(btn, false);
    showToast('خطا: ' + e.message, 'error');
  }
}

async function toggleForce(patchId) {
  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches/toggle_force`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch_id: patchId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('سیاست پچ به‌روزرسانی شد.', 'info');
      await loadPatches();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    showToast('خطا: ' + e.message, 'error');
  }
}

async function deletePatch(patchId) {
  if (!confirm('آیا از حذف دائمی این پچ از سرور اطمینان دارید؟')) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/patches/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch_id: patchId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('پچ با موفقیت حذف گردید.', 'info');
      await loadApps();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    showToast('خطا: ' + e.message, 'error');
  }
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
              <span class="text-slate-400 block text-[10px]">پچ / APK:</span>
              <span class="font-bold text-slate-800">${a.total_patches || 0} / ${a.total_releases || 0}</span>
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
  closeAppModal();
  renderCurrentAppHeader();
  loadPatches();
  loadReleases();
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

    const res = await apiFetch(`${BASE_PATH}/api/apps`, {
      method: 'POST',
      body: formData
    });
    const data = await res.json();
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

  try {
    const res = await apiFetch(`${BASE_PATH}/api/apps/update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: appId, name, package_name: pkg, description: desc })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('تغییرات برنامه با موفقیت ذخیره شد.', 'success');
      closeEditAppModal();
      await loadApps();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (err) {
    showToast('خطا در ذخیره تغییرات.', 'error');
  }
}

async function deleteApp(appId, appName) {
  if (!confirm(`آیا از حذف دائمی برنامه «${appName || appId}» اطمینان دارید؟`)) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/apps/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: appId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast(`برنامه ${appName || appId} حذف گردید.`, 'info');
      if (currentAppId === appId) currentAppId = '';
      await loadApps();
    } else {
      showToast('خطا در حذف برنامه: ' + (data.error || 'ناشناخته'), 'error');
    }
  } catch (err) {
    showToast('خطای شبکه: ' + err.message, 'error');
  }
}

async function loadReleases() {
  const tbody = document.getElementById('releases-table-body');
  if (!currentAppId) {
    allReleasesData = [];
    if (tbody) tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">ابتدا یک برنامه انتخاب کنید.</td></tr>';
    return;
  }
  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases?app_id=${encodeURIComponent(currentAppId)}`);
    const data = await res.json();
    allReleasesData = Array.isArray(data) ? data : (data.releases || []);

    updateDashboardChannelCards();

    const countEl = document.getElementById('table-release-count');
    if (countEl) countEl.textContent = allReleasesData.length + ' نسخه';
    if (!tbody) return;

    if (allReleasesData.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center py-8 text-slate-400">هیچ فایل APK برای این برنامه ثبت نشده است.</td></tr>';
      return;
    }

    tbody.innerHTML = allReleasesData.map(r => {
      const isActive = r.is_active === 1;
      const isForce = r.is_force === 1;
      const isBeta = r.channel === 'beta';
      const bgClass = isActive ? 'bg-blue-50/50' : 'hover:bg-slate-50/80';
      const statusBadge = isActive
        ? '<span class="text-[10px] bg-emerald-100 text-emerald-800 border border-emerald-200 px-2 py-0.5 rounded font-bold">فعال</span>'
        : '<span class="text-[10px] bg-slate-100 text-slate-600 border border-slate-200 px-2 py-0.5 rounded font-bold">آرشیو</span>';

      return `
        <tr class="${bgClass} transition-colors">
          <td class="py-3 px-3">
            <div class="flex flex-col">
              <span class="font-bold text-slate-900 font-mono text-sm" dir="ltr">v${escapeHtml(r.version_name)}</span>
              <span class="text-[10px] text-slate-400 font-mono" dir="ltr">build ${r.version_code}</span>
            </div>
          </td>
          <td class="py-3 px-3 text-center">${getChannelBadge(r.channel)}</td>
          <td class="py-3 px-3 text-center">${statusBadge}</td>
          <td class="py-3 px-3 text-center">
            <button onclick="toggleForceRelease(${r.id})" class="px-2 py-0.5 rounded text-[11px] font-bold border transition-colors ${isForce ? 'bg-red-100 text-red-700 border-red-200' : 'bg-slate-100 text-slate-600 border-slate-200 hover:bg-slate-200'}">
              ${isForce ? 'اجباری' : 'اختیاری'}
            </button>
          </td>
          <td class="py-3 px-3 text-center text-xs">
            <div class="flex flex-col items-center gap-0.5">
              <span class="font-bold text-slate-700" dir="ltr">${escapeHtml(r.formatted_size)}</span>
              <span class="text-[10px] text-slate-400">${r.download_count || 0} دانلود</span>
            </div>
          </td>
          <td class="py-3 px-3">
            <div class="flex flex-col">
              <span class="text-[10px] text-slate-400 font-mono" dir="ltr">${escapeHtml(r.created_at)}</span>
              <span class="text-xs text-slate-600 truncate max-w-xs" title="${escapeHtml(r.release_notes || '')}">${escapeHtml(r.release_notes || '-')}</span>
            </div>
          </td>
          <td class="py-3 px-3 text-left whitespace-nowrap" dir="ltr">
            <div class="flex items-center justify-end gap-1.5">
              ${r.download_url ? `
                <a href="${escapeHtml(r.download_url)}" target="_blank" class="h-7 px-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-xs font-bold inline-flex items-center border border-slate-200">
                  دانلود
                </a>
              ` : ''}
              ${isBeta ? `
                <button onclick="promoteReleaseById(${r.id}, this)" class="h-7 px-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold">
                  انتشار در Stable
                </button>
              ` : ''}
              ${!isActive ? `
                <button onclick="activateRelease(${r.id})" class="h-7 px-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold">
                  فعال‌سازی
                </button>
              ` : ''}
              <button onclick="deleteRelease(${r.id})" class="h-7 px-2 bg-white hover:bg-red-50 text-slate-500 hover:text-red-600 rounded-lg text-xs border border-slate-200">
                حذف
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    console.error('loadReleases error:', e);
  }
}

async function activateRelease(releaseId) {
  if (!confirm('آیا از فعال‌سازی این نسخه APK در کانال خودش اطمینان دارید؟')) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases/activate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: currentAppId, release_id: releaseId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('نسخه APK با موفقیت فعال شد.', 'success');
      await loadApps();
    } else {
      showToast('خطا: ' + data.error, 'error');
    }
  } catch (e) {
    showToast('خطای شبکه', 'error');
  }
}

function promoteReleaseById(releaseId, btn) {
  const r = allReleasesData.find(x => x.id === releaseId);
  if (r) promoteRelease(r.id, r.version_name, btn);
}

async function promoteRelease(releaseId, versionName, btn) {
  if (!confirm(`نسخه APK v${versionName} به کانال Stable منتقل می‌شود. مطمئن هستید؟`)) return;
  setButtonBusy(btn, true, 'در حال انتشار...');
  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases/promote`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app_id: currentAppId, release_id: releaseId })
    });
    const data = await parseJsonResponse(res);
    if (data.ok) {
      if (btn) btn.textContent = 'منتشر شد در Stable';
      showToast(`نسخه APK v${data.version_name} تأیید و در کانال Stable منتشر شد!`, 'success');
      await loadApps();
    } else {
      setButtonBusy(btn, false);
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    setButtonBusy(btn, false);
    showToast('خطای شبکه: ' + e.message, 'error');
  }
}

async function toggleForceRelease(releaseId) {
  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases/toggle_force`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ release_id: releaseId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('سیاست نسخه APK به‌روزرسانی شد.', 'info');
      await loadApps();
    } else {
      showToast('خطا: ' + (data.error || 'نامشخص'), 'error');
    }
  } catch (e) {
    showToast('خطا: ' + e.message, 'error');
  }
}

async function deleteRelease(releaseId) {
  if (!confirm('آیا از حذف این فایل APK اطمینان دارید؟')) return;
  try {
    const res = await apiFetch(`${BASE_PATH}/api/releases/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ release_id: releaseId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('فایل APK حذف شد.', 'info');
      await loadApps();
    } else {
      showToast('خطا: ' + data.error, 'error');
    }
  } catch (e) {
    showToast('خطای شبکه', 'error');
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
