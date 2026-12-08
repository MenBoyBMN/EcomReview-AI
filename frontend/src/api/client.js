const DEFAULT_ENV_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '');
export const IS_PRODUCTION_APP =
  (import.meta.env.VITE_APP_MODE || '').trim().toLowerCase() === 'production';

try {
  localStorage.removeItem('ecomreview_connection_mode');
} catch {
  // ignore storage errors
}

let inFlightRefreshPromise = null;

function notifyBackendUnreachable(message) {
  window.dispatchEvent(
    new CustomEvent('ecomreview:backend-unreachable', {
      detail: { message },
    })
  );
}

function notifyBackendReachable() {
  window.dispatchEvent(new CustomEvent('ecomreview:backend-reachable'));
}

async function tryRefreshSession(baseUrl) {
  if (!inFlightRefreshPromise) {
    inFlightRefreshPromise = fetch(`${baseUrl}/api/v1/auth/refresh`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    })
      .then((res) => res.ok)
      .catch(() => false)
      .finally(() => {
        inFlightRefreshPromise = null;
      });
  }
  return inFlightRefreshPromise;
}

export function getConnectionConfig() {
  if (IS_PRODUCTION_APP) {
    return { baseUrl: DEFAULT_ENV_BASE };
  }
  const baseUrl = (
    localStorage.getItem('ecomreview_api_base_url') ?? DEFAULT_ENV_BASE
  ).replace(/\/+$/, '');
  return { baseUrl };
}

export function setConnectionConfig({ baseUrl } = {}) {
  if (IS_PRODUCTION_APP) {
    return;
  }
  try {
    localStorage.removeItem('ecomreview_connection_mode');
  } catch {
    // ignore storage errors
  }
  if (baseUrl !== undefined) {
    localStorage.setItem('ecomreview_api_base_url', String(baseUrl).trim().replace(/\/+$/, ''));
  }
}

function sanitizeHeaderValue(value, fallback = '') {
  const normalized = String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/đ/g, 'd')
    .replace(/Đ/g, 'D')
    .replace(/[^\x20-\x7E]/g, '')
    .trim();
  return normalized || fallback;
}

function buildHeaders(extra = {}, includeJsonContentType = false) {
  const headers = { ...extra };
  if (!IS_PRODUCTION_APP) {
    const apiKey = sanitizeHeaderValue(localStorage.getItem('ecomreview_api_key'), '');
    const reviewer = sanitizeHeaderValue(
      localStorage.getItem('ecomreview_reviewer'),
      'chu_shop_aomua'
    );
    headers['X-Reviewer'] = reviewer;
    if (apiKey) {
      headers['X-API-Key'] = apiKey;
    }
  }
  if (includeJsonContentType && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  return headers;
}

async function rawFetchJson(path, options = {}) {
  const { baseUrl } = getConnectionConfig();
  const url = `${baseUrl}${path}`;
  const hasJsonBody = options.body !== undefined && !(options.body instanceof FormData);
  const headers = buildHeaders(options.headers, hasJsonBody);

  let response;
  try {
    response = await fetch(url, {
      credentials: 'include',
      ...options,
      headers,
    });
  } catch (networkErr) {
    if (networkErr?.name === 'AbortError') {
      throw networkErr;
    }
    console.error('[EcomReview API]', url, networkErr);
    const msg =
      'Không thể kết nối tới máy chủ Backend. Vui lòng kiểm tra xem máy chủ Backend đã được khởi động chưa.';
    const err = new Error(msg);
    err.isBackendUnreachable = true;
    notifyBackendUnreachable(msg);
    throw err;
  }

  const contentType = response.headers.get('content-type') || '';
  const isJson = contentType.includes('application/json');

  if (!response.ok) {
    // When Vite proxy cannot reach 127.0.0.1:8000 or static host has no /api route,
    // it returns non-JSON 500/502/503/504 or 404 HTML/text.
    if (!isJson && (response.status >= 500 || response.status === 404)) {
      const msg = `Không thể kết nối tới máy chủ Backend (HTTP ${response.status}). Vui lòng đảm bảo máy chủ Backend đang chạy.`;
      const err = new Error(msg);
      err.isBackendUnreachable = true;
      err.status = response.status;
      notifyBackendUnreachable(msg);
      throw err;
    }

    if (isJson) {
      notifyBackendReachable();
    }

    let rawDetail = null;
    let errorDetail = `HTTP ${response.status}`;
    if (isJson) {
      try {
        const errJson = await response.json();
        rawDetail = errJson.detail;
        if (Array.isArray(rawDetail)) {
          errorDetail = rawDetail
            .map((d) =>
              typeof d === 'object' && d !== null ? d.msg || JSON.stringify(d) : String(d)
            )
            .join('; ');
        } else if (typeof rawDetail === 'object' && rawDetail !== null) {
          errorDetail = rawDetail.message || rawDetail.reason || JSON.stringify(rawDetail);
        } else {
          errorDetail = rawDetail || errJson.message || errorDetail;
        }
      } catch {
        // ignore json parse error
      }
    }

    const isAccountLocked =
      response.headers.get('x-account-locked') === '1' ||
      (rawDetail && typeof rawDetail === 'object' && rawDetail.code === 'ACCOUNT_LOCKED');

    if (isAccountLocked) {
      const lockInfo =
        rawDetail && typeof rawDetail === 'object'
          ? rawDetail
          : {
              code: 'ACCOUNT_LOCKED',
              scope: 'account',
              title: 'Tài khoản đã bị tạm khóa',
              reason: errorDetail,
            };
      if (!path.startsWith('/api/v1/auth/login')) {
        window.dispatchEvent(new CustomEvent('ecomreview:account-locked', { detail: lockInfo }));
      }
      const err = new Error(lockInfo.reason || lockInfo.title || errorDetail);
      err.status = response.status;
      err.isAccountLocked = true;
      err.lockInfo = lockInfo;
      throw err;
    }

    if (rawDetail && typeof rawDetail === 'object' && rawDetail.code === 'SHOP_SUSPENDED') {
      window.dispatchEvent(new CustomEvent('ecomreview:shop-suspended', { detail: rawDetail }));
    }

    if (
      response.status === 401 &&
      !options._retried &&
      !path.startsWith('/api/v1/auth/login') &&
      !path.startsWith('/api/v1/auth/refresh') &&
      !path.startsWith('/api/v1/auth/logout')
    ) {
      const refreshed = await tryRefreshSession(baseUrl);
      if (refreshed) {
        return rawFetchJson(path, { ...options, _retried: true });
      }
      window.dispatchEvent(new CustomEvent('ecomreview:unauthorized'));
    } else if (response.status === 401) {
      window.dispatchEvent(new CustomEvent('ecomreview:unauthorized'));
    }

    const err = new Error(errorDetail);
    err.status = response.status;
    throw err;
  }

  if (!isJson) {
    const msg =
      'Máy chủ Backend trả về dữ liệu không hợp lệ (không phải JSON). Vui lòng kiểm tra địa chỉ máy chủ Backend.';
    const err = new Error(msg);
    err.isBackendUnreachable = true;
    notifyBackendUnreachable(msg);
    throw err;
  }

  notifyBackendReachable();
  return response.json();
}

export const api = {
  // Pilot Auth & Shop Management
  login: (email, password) =>
    rawFetchJson('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  logout: () =>
    rawFetchJson('/api/v1/auth/logout', {
      method: 'POST',
    }),

  changePassword: (currentPassword, newPassword) =>
    rawFetchJson('/api/v1/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    }),

  getMe: () => rawFetchJson('/api/v1/auth/me'),

  getShops: () => rawFetchJson('/api/v1/shops'),

  getIndustries: () => rawFetchJson('/api/v1/industries'),

  getChannels: () => rawFetchJson('/api/v1/channels'),

  getImportPresets: () => rawFetchJson('/api/v1/reviews/import-presets'),

  getImportTemplateUrl: (preset = 'generic') => {
    const { baseUrl } = getConnectionConfig();
    return `${baseUrl}/api/v1/reviews/import-template?preset=${encodeURIComponent(preset)}`;
  },

  updateShopAlerts: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/alerts`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  updateShopProfile: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/profile`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  sendWeeklyDigest: (slug, { force = false, previewOnly = false } = {}) => {
    const q = new URLSearchParams({
      force: String(Boolean(force)),
      preview_only: String(Boolean(previewOnly)),
    });
    return rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/digest/send?${q.toString()}`, {
      method: 'POST',
    });
  },

  testShopAlerts: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/alerts/test`, {
      method: 'POST',
    }),

  getShopConnectors: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/connectors`),

  authorizeShopConnector: (slug, platform, redirectUrl) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/connectors/${encodeURIComponent(platform)}/authorize`,
      {
        method: 'POST',
        body: JSON.stringify({ redirect_url: redirectUrl }),
      }
    ),

  saveManualConnector: (slug, platform, payload) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/connectors/${encodeURIComponent(platform)}/manual`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  disconnectShopConnector: (slug, platform) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/connectors/${encodeURIComponent(platform)}`,
      {
        method: 'DELETE',
      }
    ),

  syncShopConnector: (slug, platform, payload = {}) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/connectors/${encodeURIComponent(platform)}/sync`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  retryPushReply: (replyId) =>
    rawFetchJson(`/api/v1/reviews/replies/${replyId}/retry-push`, {
      method: 'POST',
    }),

  bulkCreateReplyDrafts: (payload) =>
    rawFetchJson('/api/v1/reviews/bulk-reply-draft', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  bulkUpdateReplyStatus: (payload) =>
    rawFetchJson('/api/v1/reviews/replies/bulk-status', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  triggerAutoReply5Star: (payload) =>
    rawFetchJson('/api/v1/reviews/auto-reply-5star', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  markActionImplemented: (actionId, implementedAt = null) =>
    rawFetchJson(`/api/v1/actions/${actionId}/implemented`, {
      method: 'POST',
      body: JSON.stringify({
        ...(implementedAt ? { implemented_at: implementedAt } : {}),
      }),
    }),

  // Phase 3B: Agency Executive, Owner Team Management, Account Registration & System Capacity
  getExecutiveSummary: () => rawFetchJson('/api/v1/executive/summary'),

  getTeamUsers: () => rawFetchJson('/api/v1/team/users'),

  getCskhWorkload: (scenarioTag = 'real_shop') =>
    rawFetchJson(`/api/v1/team/cskh-workload?scenario_tag=${encodeURIComponent(scenarioTag)}`),

  assignReview: (reviewId, payload) =>
    rawFetchJson(`/api/v1/reviews/${encodeURIComponent(reviewId)}/assign`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateReviewCase: (reviewId, payload) =>
    rawFetchJson(`/api/v1/reviews/${encodeURIComponent(reviewId)}/case`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  getNotifications: ({ limit = 30, unreadOnly = false } = {}) => {
    const q = new URLSearchParams({
      limit: String(limit),
      unread_only: unreadOnly ? 'true' : 'false',
    });
    return rawFetchJson(`/api/v1/notifications?${q.toString()}`);
  },

  markNotificationsRead: (notificationId = null) =>
    rawFetchJson('/api/v1/notifications/read', {
      method: 'POST',
      body: JSON.stringify({ notification_id: notificationId }),
    }),

  createTeamUser: (payload) =>
    rawFetchJson('/api/v1/team/users', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateTeamUserStatus: (userId, isActive, reason = '') =>
    rawFetchJson(`/api/v1/team/users/${userId}/status`, {
      method: 'PATCH',
      body: JSON.stringify({
        is_active: Boolean(isActive),
        reason: reason ? String(reason).trim() : null,
      }),
    }),

  updateTeamUser: (userId, payload) =>
    rawFetchJson(`/api/v1/team/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  resetTeamUserPassword: (userId, newPassword) =>
    rawFetchJson(`/api/v1/team/users/${userId}/reset-password`, {
      method: 'POST',
      body: JSON.stringify({ new_password: newPassword }),
    }),

  getCskhPerformance: (scenarioTag = '') => {
    const qs = scenarioTag ? `?scenario_tag=${encodeURIComponent(scenarioTag)}` : '';
    return rawFetchJson(`/api/v1/team/cskh-performance${qs}`);
  },

  createWorkspaceShop: (payload) =>
    rawFetchJson('/api/v1/workspace/shops', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  registerAccount: (payload) =>
    rawFetchJson('/api/v1/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Admin Console endpoints
  getAdminOverview: (monthKey = '') => {
    const qs = monthKey ? `?month_key=${encodeURIComponent(monthKey)}` : '';
    return rawFetchJson(`/api/v1/admin/overview${qs}`);
  },

  getAdminUsers: () => rawFetchJson('/api/v1/users'),

  createAdminUser: (payload) =>
    rawFetchJson('/api/v1/users', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminUser: (userId, payload) =>
    rawFetchJson(`/api/v1/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  resetAdminUserPassword: (userId, newPassword) =>
    rawFetchJson(`/api/v1/users/${userId}/reset-password`, {
      method: 'POST',
      body: JSON.stringify({ new_password: newPassword }),
    }),

  updateAdminUserStatus: (userId, isActive, reason = '') =>
    rawFetchJson(`/api/v1/users/${userId}/status`, {
      method: 'PATCH',
      body: JSON.stringify({
        is_active: Boolean(isActive),
        reason: reason ? String(reason).trim() : null,
      }),
    }),

  createAdminShop: (payload) =>
    rawFetchJson('/api/v1/shops', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminShopStatus: (slug, isActive, reason = '') =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/status`, {
      method: 'PATCH',
      body: JSON.stringify({
        is_active: Boolean(isActive),
        reason: reason ? String(reason).trim() : null,
      }),
    }),

  getAuditLogs: (scenarioTag = '', limit = 100, { actorRole = '', search = '' } = {}) => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (scenarioTag) q.set('scenario_tag', scenarioTag);
    if (actorRole) q.set('actor_role', actorRole);
    if (search) q.set('search', search);
    return rawFetchJson(`/api/v1/audit-logs?${q.toString()}`);
  },

  getAdminJobs: ({ status = '', scenarioTag = '', limit = 50 } = {}) => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (status) q.set('status', status);
    if (scenarioTag) q.set('scenario_tag', scenarioTag);
    return rawFetchJson(`/api/v1/admin/jobs?${q.toString()}`);
  },

  dismissAdminJob: (jobId, note = '') =>
    rawFetchJson(`/api/v1/admin/jobs/${jobId}/dismiss`, {
      method: 'POST',
      body: JSON.stringify({ note }),
    }),

  getAdminDlq: (limit = 50) => rawFetchJson(`/api/v1/admin/jobs/dlq?limit=${limit}`),

  getSystemCapacity: (scenarioTag = '', monthKey = '') => {
    const q = new URLSearchParams();
    if (scenarioTag) q.set('scenario_tag', scenarioTag);
    if (monthKey) q.set('month_key', monthKey);
    const qs = q.toString() ? `?${q.toString()}` : '';
    return rawFetchJson(`/api/v1/system/capacity${qs}`);
  },

  // 1. GET /api/v1/health
  getHealth: () => rawFetchJson('/api/v1/health'),

  // 2. POST /api/v1/reviews/upload
  uploadReviews: (payload) =>
    rawFetchJson('/api/v1/reviews/upload', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // 16. POST /api/v1/reviews/upload-file
  uploadReviewFile: (formData) =>
    rawFetchJson('/api/v1/reviews/upload-file', {
      method: 'POST',
      body: formData,
    }),

  // 17. GET /api/v1/reviews/{review_id}/replies
  getReviewReplies: (reviewId, scenarioTag = 'real_shop') => {
    const q = new URLSearchParams({ scenario_tag: scenarioTag });
    return rawFetchJson(`/api/v1/reviews/${encodeURIComponent(reviewId)}/replies?${q.toString()}`);
  },

  // 18. POST /api/v1/reviews/replies/{reply_id}/status
  updateReplyStatus: (replyId, status, replyText = null) =>
    rawFetchJson(`/api/v1/reviews/replies/${replyId}/status`, {
      method: 'POST',
      body: JSON.stringify({
        status,
        ...(replyText !== null ? { reply_text: replyText } : {}),
      }),
    }),

  // 3. POST /api/v1/analyze/run
  runAnalysis: (payload) =>
    rawFetchJson('/api/v1/analyze/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // 4. GET /api/v1/jobs/{job_id}
  getJobStatus: (jobId) => rawFetchJson(`/api/v1/jobs/${jobId}`),

  // 5. GET /api/v1/stats/overview
  getOverviewStats: (scenarioTag = 'real_shop', minN = 3) =>
    rawFetchJson(
      `/api/v1/stats/overview?scenario_tag=${encodeURIComponent(scenarioTag)}&min_n=${minN}`
    ),

  // 6. GET /api/v1/insights
  getInsights: (scenarioTag = 'real_shop', kind = '') => {
    const q = new URLSearchParams({ scenario_tag: scenarioTag });
    if (kind) q.set('kind', kind);
    return rawFetchJson(`/api/v1/insights?${q.toString()}`);
  },

  // 7. POST /api/v1/actions/generate
  generateActions: (scenarioTag = 'real_shop', minN = 3, maxActions = 6) =>
    rawFetchJson('/api/v1/actions/generate', {
      method: 'POST',
      body: JSON.stringify({
        scenario_tag: scenarioTag,
        min_n: minN,
        max_actions: maxActions,
      }),
    }),

  // 8. GET /api/v1/actions
  getActions: (
    scenarioTag = 'real_shop',
    isMarketing = null,
    status = '',
    includeArchived = false
  ) => {
    const q = new URLSearchParams({ scenario_tag: scenarioTag });
    if (isMarketing !== null && isMarketing !== undefined && isMarketing !== '') {
      q.set('is_marketing', String(isMarketing));
    }
    if (status) q.set('status', status);
    if (includeArchived) q.set('include_archived', 'true');
    return rawFetchJson(`/api/v1/actions?${q.toString()}`);
  },

  // 9. POST /api/v1/actions/{action_id}/decision
  submitActionDecision: (actionId, payload) =>
    rawFetchJson(`/api/v1/actions/${actionId}/decision`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // 10. GET /api/v1/reviews
  getReviews: ({
    scenarioTag = 'real_shop',
    platform = '',
    aspect = '',
    polarity = '',
    rating = '',
    maxRating = '',
    unratedOnly = false,
    replyStatus = '',
    slaOverdueOnly = false,
    anomalyOnly = false,
    intentType = '',
    branchName = '',
    q: searchQuery = '',
    queue = '',
    sort = '',
    assignedToMe = false,
    reviewIds = '',
    limit = 50,
    offset = 0,
  } = {}) => {
    const q = new URLSearchParams({
      scenario_tag: scenarioTag,
      limit: String(limit),
      offset: String(offset),
    });
    if (platform) q.set('platform', platform);
    if (aspect) q.set('aspect', aspect);
    if (polarity) q.set('polarity', polarity);
    if (rating !== '' && rating !== null && rating !== undefined) q.set('rating', String(rating));
    if (maxRating !== '' && maxRating !== null && maxRating !== undefined) {
      q.set('max_rating', String(maxRating));
    }
    if (unratedOnly) q.set('unrated_only', 'true');
    if (replyStatus) q.set('reply_status', replyStatus);
    if (slaOverdueOnly) q.set('sla_overdue_only', 'true');
    if (anomalyOnly) q.set('anomaly_only', 'true');
    if (intentType) q.set('intent_type', intentType);
    if (branchName) q.set('branch_name', branchName);
    if (searchQuery) q.set('q', searchQuery);
    if (queue) q.set('queue', queue);
    if (sort) q.set('sort', sort);
    if (assignedToMe) q.set('assigned_to_me', 'true');
    if (reviewIds) q.set('review_ids', reviewIds);
    return rawFetchJson(`/api/v1/reviews?${q.toString()}`);
  },

  // 11. GET /api/v1/trends
  getTrends: (scenarioTag = 'real_shop', period = 'month', aspect = '', minN = 2) => {
    const q = new URLSearchParams({
      scenario_tag: scenarioTag,
      period,
      min_n: String(minN),
    });
    if (aspect) q.set('aspect', aspect);
    return rawFetchJson(`/api/v1/trends?${q.toString()}`);
  },

  // 12. GET /api/v1/alerts
  getAlerts: (scenarioTag = 'real_shop', period = 'month', minN = 3, minDeltaPp = 8.0) => {
    const q = new URLSearchParams({
      scenario_tag: scenarioTag,
      period,
      min_n: String(minN),
      min_delta_pp: String(minDeltaPp),
    });
    return rawFetchJson(`/api/v1/alerts?${q.toString()}`);
  },

  // 13. POST /api/v1/reviews/{review_id}/reply-draft
  createReplyDraft: (
    reviewId,
    scenarioTag = 'real_shop',
    mode = 'template',
    intent = 'general'
  ) => {
    const q = new URLSearchParams({
      scenario_tag: scenarioTag,
      mode,
      intent: intent || 'general',
    });
    return rawFetchJson(`/api/v1/reviews/${encodeURIComponent(reviewId)}/reply-draft?${q.toString()}`, {
      method: 'POST',
    });
  },

  // 14. GET /api/v1/actions/{action_id}/impact
  getActionImpact: (actionId, windowDays = 30, since = '', minN = 2) => {
    const q = new URLSearchParams({
      window_days: String(windowDays),
      min_n: String(minN),
    });
    if (since) q.set('since', since);
    return rawFetchJson(`/api/v1/actions/${actionId}/impact?${q.toString()}`);
  },

  getActionAssets: (actionId, scenarioTag = 'real_shop') =>
    rawFetchJson(
      `/api/v1/actions/${actionId}/assets?scenario_tag=${encodeURIComponent(scenarioTag)}`
    ),

  generateActionAssets: (actionId, payload) =>
    rawFetchJson(`/api/v1/actions/${actionId}/assets`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateMarketingAsset: (assetId, payload) =>
    rawFetchJson(`/api/v1/marketing-assets/${assetId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // 15. GET /api/v1/reports/export with Auth headers
  downloadReport: async (scenarioTag = 'real_shop', format = 'xlsx') => {
    const { baseUrl } = getConnectionConfig();
    const q = new URLSearchParams({
      scenario_tag: scenarioTag,
      format,
    });
    const url = `${baseUrl}/api/v1/reports/export?${q.toString()}`;
    let res;
    try {
      res = await fetch(url, {
        credentials: 'include',
        headers: buildHeaders(),
      });
    } catch {
      const msg =
        'Không thể kết nối tới máy chủ Backend để tải báo cáo. Vui lòng kiểm tra máy chủ Backend.';
      const err = new Error(msg);
      err.isBackendUnreachable = true;
      notifyBackendUnreachable(msg);
      throw err;
    }

    if (!res.ok) {
      const contentType = res.headers.get('content-type') || '';
      const isJson = contentType.includes('application/json');
      if (!isJson && (res.status >= 500 || res.status === 404)) {
        const msg = `Không thể kết nối tới máy chủ Backend (HTTP ${res.status}). Vui lòng đảm bảo máy chủ Backend đang chạy.`;
        const err = new Error(msg);
        err.isBackendUnreachable = true;
        err.status = res.status;
        notifyBackendUnreachable(msg);
        throw err;
      }
      if (isJson) {
        try {
          const errJson = await res.json();
          const rawDetail = errJson.detail;
          if (
            res.headers.get('x-account-locked') === '1' ||
            (rawDetail && typeof rawDetail === 'object' && rawDetail.code === 'ACCOUNT_LOCKED')
          ) {
            window.dispatchEvent(
              new CustomEvent('ecomreview:account-locked', { detail: rawDetail })
            );
            throw new Error(rawDetail?.reason || 'Tài khoản đã bị tạm khóa.');
          }
          if (rawDetail && typeof rawDetail === 'object' && rawDetail.message) {
            throw new Error(rawDetail.message);
          }
        } catch (innerErr) {
          if (innerErr instanceof Error && innerErr.message) {
            throw innerErr;
          }
        }
      }
      throw new Error(`Tải báo cáo thất bại (${res.status} ${res.statusText})`);
    }

    notifyBackendReachable();
    const blob = await res.blob();
    const blobUrl = window.URL.createObjectURL(blob);
    if (format === 'html') {
      window.open(blobUrl, '_blank', 'noopener,noreferrer');
    } else {
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = `EcomReview_Report_${scenarioTag}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 10000);
  },

  // Stage 3/4: 5 Independent Shop Types, Channel Analytics, Facebook Messenger,
  // Website REST Bridge, Offline Branches & Counter QR, Quick Reply Templates
  getShopTypes: () => rawFetchJson('/api/v1/shop-types'),

  getChannelAnalytics: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/channel-analytics`),

  getShopApiKeys: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/api-keys`),

  createShopApiKey: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/api-keys`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  revokeShopApiKey: (slug, keyId) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/api-keys/${keyId}`, {
      method: 'DELETE',
    }),

  // Facebook Fanpage & Messenger
  getFacebookPostInsights: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/facebook/post-insights`),

  getFacebookMessengerThreads: (slug, { intentTag = '', status = '', limit = 50 } = {}) => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (intentTag) q.set('intent_tag', intentTag);
    if (status) q.set('status', status);
    return rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/messenger/threads?${q.toString()}`
    );
  },

  getFacebookMessengerMessages: (slug, threadId) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/messenger/threads/${encodeURIComponent(threadId)}/messages`
    ),

  replyFacebookMessengerThread: (slug, threadId, messageText) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/messenger/threads/${encodeURIComponent(threadId)}/reply`,
      {
        method: 'POST',
        body: JSON.stringify({ message_text: messageText }),
      }
    ),

  draftFacebookMessengerReply: (slug, threadId, intent = 'general', mode = 'template') =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/messenger/threads/${encodeURIComponent(threadId)}/reply-draft`,
      {
        method: 'POST',
        body: JSON.stringify({ intent, mode }),
      }
    ),

  syncFacebookMessenger: (slug, limit = 20) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/messenger/sync?limit=${limit}`,
      { method: 'POST' }
    ),

  sendFacebookPrivateReply: (slug, reviewId, messageText) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/comments/${encodeURIComponent(reviewId)}/private-reply`,
      {
        method: 'POST',
        body: JSON.stringify({ message_text: messageText }),
      }
    ),

  hideFacebookComment: (slug, reviewId, isHidden = true) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/facebook/comments/${encodeURIComponent(reviewId)}/hide`,
      {
        method: 'POST',
        body: JSON.stringify({ is_hidden: Boolean(isHidden) }),
      }
    ),

  // Website 2-Way REST Bridge
  getWebsiteBridge: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/website-bridge`),

  updateWebsiteBridge: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/website-bridge`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  testWebsiteBridge: (slug, payload = { test_pull: true, test_webhook: true }) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/website-bridge/test`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  pullWebsiteBridgeReviews: (slug, analyzerMethod = 'auto') =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/website-bridge/pull?analyzer_method=${encodeURIComponent(analyzerMethod)}`,
      { method: 'POST' }
    ),

  getWebsiteDeliveryLogs: (slug, limit = 50) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/website-bridge/delivery-logs?limit=${limit}`
    ),

  retryWebsiteDeliveryLog: (slug, logId) =>
    rawFetchJson(
      `/api/v1/shops/${encodeURIComponent(slug)}/website-bridge/delivery-logs/${logId}/retry`,
      { method: 'POST' }
    ),

  // Offline Store Branches & Public Counter QR Form
  getOfflineBranches: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/branches`),

  createOfflineBranch: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/branches`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateOfflineBranch: (slug, branchId, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/branches/${branchId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteOfflineBranch: (slug, branchId) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/branches/${branchId}`, {
      method: 'DELETE',
    }),

  getOfflineBranchQrSvg: async (slug, branchId) => {
    const { baseUrl } = getConnectionConfig();
    const url = `${baseUrl}/api/v1/shops/${encodeURIComponent(slug)}/branches/${branchId}/qr.svg`;
    const res = await fetch(url, { credentials: 'include', headers: buildHeaders() });
    if (!res.ok) {
      throw new Error(`Không thể tải mã QR (HTTP ${res.status})`);
    }
    return res.text();
  },

  getPublicFeedbackInfo: (qrToken) =>
    rawFetchJson(`/api/v1/public/feedback/${encodeURIComponent(qrToken)}`),

  submitPublicFeedback: (qrToken, payload) =>
    rawFetchJson(`/api/v1/public/feedback/${encodeURIComponent(qrToken)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // CSKH Reply Export & Quick Reply Templates
  exportShopReplies: async (slug, format = 'csv') => {
    const { baseUrl } = getConnectionConfig();
    const q = new URLSearchParams({ format });
    const url = `${baseUrl}/api/v1/shops/${encodeURIComponent(slug)}/replies/export?${q.toString()}`;
    const res = await fetch(url, { credentials: 'include', headers: buildHeaders() });
    if (!res.ok) {
      throw new Error(`Xuất file phản hồi thất bại (HTTP ${res.status})`);
    }
    const blob = await res.blob();
    const blobUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = `replies_${slug}.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 10000);
  },

  getReplyTemplates: (slug) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/reply-templates`),

  createReplyTemplate: (slug, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/reply-templates`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateReplyTemplate: (slug, templateId, payload) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/reply-templates/${templateId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteReplyTemplate: (slug, templateId) =>
    rawFetchJson(`/api/v1/shops/${encodeURIComponent(slug)}/reply-templates/${templateId}`, {
      method: 'DELETE',
    }),
};

// CreBy: MenBoyBMN
