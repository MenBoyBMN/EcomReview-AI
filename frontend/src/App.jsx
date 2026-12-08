import React, { useState, useEffect, useCallback, useRef, Suspense, lazy } from 'react';
import { CheckCircle2, AlertCircle, Info, X, ServerOff, RefreshCw } from 'lucide-react';
import {
  api,
  IS_PRODUCTION_APP,
  getConnectionConfig,
  setConnectionConfig,
} from './api/client';
import { LoadingState, BackendErrorState, Button } from './components/ui';
import Sidebar, {
  NAV_ITEMS,
  getNavItemsForRole,
  getDefaultTabForRole,
} from './components/Sidebar';
import Navbar from './components/Navbar';
import LoginView from './components/LoginView';
import AccountLockedView from './components/AccountLockedView';

const AdminConsoleTab = lazy(() => import('./components/AdminConsoleTab'));
const ShopHubTab = lazy(() => import('./components/ShopHubTab'));
const CreateShopWizardModal = lazy(() => import('./components/CreateShopWizardModal'));
const PublicFeedbackPage = lazy(() => import('./components/PublicFeedbackPage'));
const OverviewTab = lazy(() => import('./components/OverviewTab'));
const InsightsAlertsTab = lazy(() => import('./components/InsightsAlertsTab'));
const ActionsTab = lazy(() => import('./components/ActionsTab'));
const ReviewsCskhTab = lazy(() => import('./components/ReviewsCskhTab'));
const EvidenceModal = lazy(() => import('./components/EvidenceModal'));
const UploadModal = lazy(() => import('./components/UploadModal'));
const AlertSettingsModal = lazy(() => import('./components/AlertSettingsModal'));
const TeamManagementModal = lazy(() => import('./components/TeamManagementModal'));
const SystemCapacityModal = lazy(() => import('./components/SystemCapacityModal'));

const VALID_TAB_IDS = new Set(NAV_ITEMS.map((item) => item.id));

function getTabFromLocation() {
  const pathSegment = (window.location.pathname || '').replace(/^\/+|\/+$/g, '').toLowerCase();
  if (pathSegment === 'admin') {
    return 'admin-overview';
  }
  if (VALID_TAB_IDS.has(pathSegment)) {
    return pathSegment;
  }
  const legacyHash = (window.location.hash || '').replace(/^#/, '').trim().toLowerCase();
  if (legacyHash === 'admin') {
    return 'admin-overview';
  }
  return VALID_TAB_IDS.has(legacyHash) ? legacyHash : 'overview';
}

function getInitialScenarioFromUrl() {
  const params = new URLSearchParams(window.location.search);
  return params.get('scenario') || 'real_shop';
}

export default function App() {
  const qrFeedbackMatch =
    typeof window !== 'undefined'
      ? window.location.pathname.match(/^\/feedback\/([^/]+)/)
      : null;
  if (qrFeedbackMatch) {
    return (
      <Suspense fallback={<LoadingState fullScreen title="Đang tải biểu mẫu góp ý..." />}>
        <PublicFeedbackPage qrToken={decodeURIComponent(qrFeedbackMatch[1])} />
      </Suspense>
    );
  }
  return <AuthenticatedApp />;
}

function AuthenticatedApp() {
  const [activeTab, setActiveTab] = useState(getTabFromLocation);
  const [scenarioTag, setScenarioTag] = useState(getInitialScenarioFromUrl);
  const [darkMode, setDarkMode] = useState(() => {
    return localStorage.getItem('ecomreview_theme') === 'dark';
  });
  const [reviewer, setReviewer] = useState(() => {
    return localStorage.getItem('ecomreview_reviewer') || 'chu_shop_aomua';
  });

  // Pre-selected aspect or notification target review when navigating -> Reviews
  const [selectedReviewAspect, setSelectedReviewAspect] = useState('');
  const [focusReviewId, setFocusReviewId] = useState('');
  const [reviewsBadgeCount, setReviewsBadgeCount] = useState(0);

  // Auth & Pilot shop states
  const [authChecked, setAuthChecked] = useState(false);
  const [shopsReady, setShopsReady] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [accountLocked, setAccountLocked] = useState(null);
  const [currentUser, setCurrentUser] = useState(null);
  const [pilotShops, setPilotShops] = useState([]);
  const [alertModalOpen, setAlertModalOpen] = useState(false);
  const [teamModalOpen, setTeamModalOpen] = useState(false);
  const [capacityModalOpen, setCapacityModalOpen] = useState(false);
  const [adminFailedJobsCount, setAdminFailedJobsCount] = useState(0);
  const userRole = String(currentUser?.role || 'owner').toLowerCase();

  // Core data states
  const [health, setHealth] = useState(null);
  const [loadingHealth, setLoadingHealth] = useState(true);
  const [backendError, setBackendError] = useState(null);
  const [retryingConnection, setRetryingConnection] = useState(false);
  const [overview, setOverview] = useState(null);
  const [insights, setInsights] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [actions, setActions] = useState([]);
  const [includeArchivedActions, setIncludeArchivedActions] = useState(false);
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [refreshTrigger, setRefreshTrigger] = useState(0);

  // Modals & Toasts
  const [evidenceModal, setEvidenceModal] = useState({
    isOpen: false,
    reviewIds: [],
    contextTitle: '',
  });
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [createShopWizardOpen, setCreateShopWizardOpen] = useState(false);
  const [toast, setToast] = useState(null);
  const reqIdRef = useRef(0);
  const bootReqIdRef = useRef(0);
  const toastTimerRef = useRef(null);

  const handleSelectTab = useCallback((tabId) => {
    setActiveTab(tabId);
    const params = new URLSearchParams(window.location.search);
    const query = params.toString() ? `?${params.toString()}` : '';
    const nextUrl = `/${tabId}${query}`;
    if (window.location.pathname !== `/${tabId}` || window.location.hash) {
      window.history.pushState(null, '', nextUrl);
    }
  }, []);

  const handleScenarioChange = useCallback(
    (nextScenario) => {
      setScenarioTag(nextScenario);
      const params = new URLSearchParams(window.location.search);
      params.set('scenario', nextScenario);
      window.history.replaceState(null, '', `/${activeTab}?${params.toString()}`);
    },
    [activeTab]
  );

  useEffect(() => {
    const initialTab = getTabFromLocation();
    const targetPath = `/${initialTab}`;
    if (window.location.pathname !== targetPath || window.location.hash) {
      const params = new URLSearchParams(window.location.search);
      const query = params.toString() ? `?${params.toString()}` : '';
      window.history.replaceState(null, '', `${targetPath}${query}`);
    }

    const onPopState = () => {
      setActiveTab(getTabFromLocation());
      setScenarioTag(getInitialScenarioFromUrl());
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) {
      root.classList.add('dark');
      localStorage.setItem('ecomreview_theme', 'dark');
    } else {
      root.classList.remove('dark');
      localStorage.setItem('ecomreview_theme', 'light');
    }
  }, [darkMode]);

  const showToast = useCallback((message, type = 'info') => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    setToast({ message, type });
    toastTimerRef.current = setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
    }, 4000);
  }, []);

  const loadScenarioData = useCallback(async () => {
    const curReqId = ++reqIdRef.current;
    if (userRole === 'admin') {
      setLoadingOverview(false);
      setLoadError(null);
      try {
        const healthRes = await api.getHealth();
        if (curReqId !== reqIdRef.current) return;
        setHealth(healthRes);
        setBackendError(null);
      } catch (err) {
        if (curReqId !== reqIdRef.current) return;
        const msg =
          err.message ||
          'Không thể kết nối tới máy chủ Backend. Vui lòng kiểm tra máy chủ Backend đã bật chưa.';
        setHealth(null);
        setLoadError(msg);
        if (err.isBackendUnreachable) {
          setBackendError(msg);
        }
      }
      return;
    }

    if (userRole !== 'admin' && !scenarioTag) {
      setLoadingOverview(false);
      setLoadError(null);
      api
        .getHealth()
        .then((healthRes) => {
          if (curReqId === reqIdRef.current) {
            setHealth(healthRes);
            setBackendError(null);
          }
        })
        .catch(() => {});
      return;
    }

    setLoadingOverview(true);
    setLoadError(null);
    try {
      if (userRole === 'cskh') {
        const [healthRes, insightsRes, alertsRes, reviewsMetaRes] = await Promise.all([
          api.getHealth(),
          api.getInsights(scenarioTag),
          api.getAlerts(scenarioTag, 'month', 3, 8.0).catch((err) => {
            if (err.isBackendUnreachable) throw err;
            showToast(err.message || 'Không thể tải cảnh báo đột biến', 'error');
            return { alerts: [] };
          }),
          api.getReviews({ scenarioTag, limit: 1 }).catch(() => null),
        ]);
        if (curReqId !== reqIdRef.current) return;
        setHealth(healthRes);
        setBackendError(null);
        setOverview(null);
        setInsights(insightsRes.insights || []);
        setAlerts(alertsRes.alerts || []);
        setActions([]);
        setReviewsBadgeCount(
          Number(reviewsMetaRes?.queue_summary?.assigned_to_me_count || 0)
        );
        return;
      }

      const [healthRes, overviewRes, insightsRes, alertsRes, actionsRes, reviewsMetaRes] =
        await Promise.all([
          api.getHealth(),
          api.getOverviewStats(scenarioTag, 3),
          api.getInsights(scenarioTag),
          api.getAlerts(scenarioTag, 'month', 3, 8.0).catch((err) => {
            if (err.isBackendUnreachable) throw err;
            showToast(err.message || 'Không thể tải cảnh báo đột biến', 'error');
            return { alerts: [] };
          }),
          api.getActions(scenarioTag, null, '', includeArchivedActions),
          api.getReviews({ scenarioTag, limit: 1 }).catch(() => null),
        ]);

      if (curReqId !== reqIdRef.current) return;
      setHealth(healthRes);
      setBackendError(null);
      setOverview(overviewRes);
      setInsights(insightsRes.insights || []);
      setAlerts(alertsRes.alerts || []);
      setActions(actionsRes.actions || []);
      setReviewsBadgeCount(
        Number(reviewsMetaRes?.queue_summary?.pending_approval_count || 0)
      );
    } catch (err) {
      if (curReqId !== reqIdRef.current) return;
      const msg =
        err.message ||
        'Không thể kết nối tới máy chủ Backend (Hãy đảm bảo uvicorn đang chạy ở cổng 8000)';
      setLoadError(msg);
      if (err.isBackendUnreachable) {
        setHealth(null);
        setBackendError(msg);
      }
      showToast(msg, 'error');
    } finally {
      if (curReqId === reqIdRef.current) {
        setLoadingOverview(false);
      }
    }
  }, [userRole, scenarioTag, includeArchivedActions, showToast]);

  const loadAuthAndShops = useCallback(async (resetToRoleDefault = false) => {
    const curBootId = ++bootReqIdRef.current;
    setLoadingHealth(true);
    setRetryingConnection(true);
    setShopsReady(false);
    if (resetToRoleDefault) {
      setAuthChecked(false);
    }
    try {
      const healthRes = await api.getHealth();
      if (curBootId !== bootReqIdRef.current) return;
      setHealth(healthRes);
      setBackendError(null);

      const meRes = await api.getMe();
      if (curBootId !== bootReqIdRef.current) return;
      setAccountLocked(null);
      const userObj = meRes.user || null;
      setCurrentUser(userObj);
      if (userObj?.email) {
        setReviewer(userObj.email);
      }
      const shopsRes = await api.getShops().catch((err) => {
        if (err.isBackendUnreachable) throw err;
        return { shops: [] };
      });
      if (curBootId !== bootReqIdRef.current) return;
      const shops = shopsRes.shops || [];
      setPilotShops(shops);
      if (shops.length > 0) {
        setScenarioTag((prev) =>
          shops.some((s) => s.slug === prev) ? prev : shops[0].slug
        );
      } else if (String(userObj?.role || 'owner').toLowerCase() !== 'admin') {
        setScenarioTag('');
      }
      if (resetToRoleDefault) {
        const nextTab = getDefaultTabForRole(userObj?.role || 'owner');
        setActiveTab(nextTab);
        const params = new URLSearchParams(window.location.search);
        const query = params.toString() ? `?${params.toString()}` : '';
        window.history.replaceState(null, '', `/${nextTab}${query}`);
      }
      setAuthRequired(false);
      setShopsReady(true);
    } catch (err) {
      if (curBootId !== bootReqIdRef.current) return;
      if (err?.name === 'AbortError') return;
      if (err.isAccountLocked) {
        setCurrentUser(null);
        setPilotShops([]);
        setOverview(null);
        setInsights([]);
        setAlerts([]);
        setActions([]);
        setShopsReady(false);
        setAuthRequired(false);
        setAccountLocked(err.lockInfo || { code: 'ACCOUNT_LOCKED', scope: 'account' });
        api.logout().catch(() => {});
      } else if (err.isBackendUnreachable) {
        setHealth(null);
        setBackendError(
          err.message ||
            'Không thể kết nối tới máy chủ Backend. Vui lòng kiểm tra xem máy chủ Backend đã được bật chưa.'
        );
      } else if (err.status === 401) {
        setCurrentUser(null);
        setPilotShops([]);
        setShopsReady(false);
        setAuthRequired(true);
      } else if (!IS_PRODUCTION_APP) {
        setAuthRequired(false);
        setShopsReady(true);
      }
    } finally {
      if (curBootId === bootReqIdRef.current) {
        setLoadingHealth(false);
        setRetryingConnection(false);
        setAuthChecked(true);
      }
    }
  }, []);

  useEffect(() => {
    loadAuthAndShops();
    const onUnauth = () => {
      setCurrentUser(null);
      setPilotShops([]);
      setShopsReady(false);
      setAuthRequired(true);
    };
    const onAccountLocked = (e) => {
      setCurrentUser(null);
      setPilotShops([]);
      setOverview(null);
      setInsights([]);
      setAlerts([]);
      setActions([]);
      setShopsReady(false);
      setAuthRequired(false);
      setAccountLocked(e.detail || { code: 'ACCOUNT_LOCKED', scope: 'account' });
      api.logout().catch(() => {});
    };
    const onShopSuspended = (e) => {
      if (e.detail?.message) {
        showToast(e.detail.message, 'error');
      }
      loadAuthAndShops(false);
    };
    const onBackendUnreachable = (e) => {
      setHealth(null);
      setBackendError(
        e.detail?.message ||
          'Không thể kết nối tới máy chủ Backend. Vui lòng kiểm tra xem máy chủ Backend đã bật chưa.'
      );
    };
    const onBackendReachable = () => {
      setBackendError(null);
    };
    window.addEventListener('ecomreview:unauthorized', onUnauth);
    window.addEventListener('ecomreview:account-locked', onAccountLocked);
    window.addEventListener('ecomreview:shop-suspended', onShopSuspended);
    window.addEventListener('ecomreview:backend-unreachable', onBackendUnreachable);
    window.addEventListener('ecomreview:backend-reachable', onBackendReachable);
    return () => {
      window.removeEventListener('ecomreview:unauthorized', onUnauth);
      window.removeEventListener('ecomreview:account-locked', onAccountLocked);
      window.removeEventListener('ecomreview:shop-suspended', onShopSuspended);
      window.removeEventListener('ecomreview:backend-unreachable', onBackendUnreachable);
      window.removeEventListener('ecomreview:backend-reachable', onBackendReachable);
    };
  }, [loadAuthAndShops, showToast]);

  // Real-time session heartbeat to lock out active tabs immediately when Admin suspends user/shop
  useEffect(() => {
    if (!authChecked || authRequired || accountLocked || currentUser?.auth_type !== 'jwt') {
      return undefined;
    }
    const checkSession = () => {
      if (document.visibilityState === 'visible') {
        api.getMe().catch(() => {});
      }
    };
    const timer = window.setInterval(checkSession, 15000);
    const onFocusOrVisible = () => checkSession();
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
    };
  }, [authChecked, authRequired, accountLocked, currentUser?.auth_type]);

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // ignore logout network errors
    }
    setCurrentUser(null);
    setPilotShops([]);
    setOverview(null);
    setInsights([]);
    setAlerts([]);
    setActions([]);
    setShopsReady(false);
    setAuthRequired(true);
    showToast('Đã đăng xuất khỏi hệ thống.', 'info');
  };

  useEffect(() => {
    if (!authChecked || authRequired || !shopsReady) return;
    if (backendError) return;
    if (userRole !== 'admin' && pilotShops.length === 0) {
      setLoadingOverview(false);
      return;
    }
    loadScenarioData();
  }, [authChecked, authRequired, shopsReady, backendError, userRole, pilotShops.length, loadScenarioData]);

  const handleOpenEvidence = (reviewIds, contextTitle = '') => {
    setEvidenceModal({
      isOpen: true,
      reviewIds,
      contextTitle,
    });
  };

  const handleNavigateReviewsWithAspect = (aspectCode) => {
    setSelectedReviewAspect(aspectCode);
    handleSelectTab('reviews');
  };

  const handleSelectNotification = (notif) => {
    if (!notif) return;
    if (notif.scenario_tag && notif.scenario_tag !== scenarioTag) {
      setScenarioTag(notif.scenario_tag);
      const params = new URLSearchParams(window.location.search);
      params.set('scenario', notif.scenario_tag);
      window.history.replaceState(null, '', `/reviews?${params.toString()}`);
    }
    if (notif.review_id) {
      setFocusReviewId(notif.review_id);
    }
    handleSelectTab('reviews');
  };

  const visibleNavItems = getNavItemsForRole(userRole);
  const defaultTab = getDefaultTabForRole(userRole);

  useEffect(() => {
    if (!authChecked || authRequired) return;
    if (!visibleNavItems.some((item) => item.id === activeTab)) {
      setActiveTab(defaultTab);
      const params = new URLSearchParams(window.location.search);
      const query = params.toString() ? `?${params.toString()}` : '';
      window.history.replaceState(null, '', `/${defaultTab}${query}`);
    }
  }, [authChecked, authRequired, activeTab, visibleNavItems, defaultTab]);

  const pendingActionsCount = actions.filter(
    (a) => (a.status || 'PENDING').toUpperCase() === 'PENDING'
  ).length;

  const currentNavItem =
    visibleNavItems.find((item) => item.id === activeTab) ||
    NAV_ITEMS.find((item) => item.id === activeTab) ||
    visibleNavItems[0] ||
    NAV_ITEMS[0];
  const activeShopInfo = pilotShops.find((s) => s.slug === scenarioTag) || null;

  if (!authChecked) {
    return (
      <LoadingState
        fullScreen
        title="Đang kết nối máy chủ Backend..."
        description="Hệ thống đang kiểm tra trạng thái máy chủ và phiên đăng nhập của bạn."
      />
    );
  }

  if (backendError && !currentUser && !authRequired) {
    return (
      <BackendErrorState
        fullScreen
        message={backendError}
        baseUrl={getConnectionConfig().baseUrl}
        retrying={retryingConnection}
        onRetry={() => loadAuthAndShops(false)}
        showConfig={!IS_PRODUCTION_APP}
        onSaveBaseUrl={({ baseUrl, apiKey }) => {
          setConnectionConfig({ baseUrl });
          if (apiKey !== undefined) {
            localStorage.setItem('ecomreview_api_key', apiKey.trim());
          }
          loadAuthAndShops(false);
        }}
      />
    );
  }

  if (accountLocked) {
    return (
      <AccountLockedView
        lockInfo={accountLocked}
        onBackToLogin={() => {
          api.logout().catch(() => {});
          setAccountLocked(null);
          setAuthRequired(true);
        }}
      />
    );
  }

  if (authRequired) {
    return (
      <div className="min-h-screen flex flex-col bg-slate-50 dark:bg-slate-950">
        {backendError && (
          <div className="bg-rose-600 text-white px-4 py-2.5 text-xs flex items-center justify-center gap-3 flex-wrap">
            <span className="inline-flex items-center gap-1.5 font-semibold">
              <ServerOff className="w-4 h-4 shrink-0" />
              <span>{backendError}</span>
            </span>
            <button
              type="button"
              onClick={() => loadAuthAndShops(false)}
              disabled={retryingConnection}
              className="px-2.5 py-1 rounded-lg bg-white/20 hover:bg-white/30 font-semibold inline-flex items-center gap-1"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${retryingConnection ? 'animate-spin' : ''}`} />
              <span>Thử lại</span>
            </button>
          </div>
        )}
        <div className="flex-1 flex flex-col">
          <LoginView
            onLoginSuccess={() => {
              setAccountLocked(null);
              loadAuthAndShops(true);
            }}
            onAccountLocked={(info) => {
              setAuthRequired(false);
              setAccountLocked(info || { code: 'ACCOUNT_LOCKED', scope: 'account' });
            }}
          />
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100">
      {/* Left Navigation Sidebar */}
      <Sidebar
        activeTab={activeTab}
        onSelectTab={handleSelectTab}
        userRole={userRole}
        currentUser={currentUser}
        activeShopInfo={activeShopInfo}
        insightsCount={insights.length}
        pendingActionsCount={pendingActionsCount}
        actionsCount={actions.length}
        reviewsBadgeCount={reviewsBadgeCount}
        adminFailedJobsCount={adminFailedJobsCount}
        health={health}
        loadingHealth={loadingHealth}
      />

      {/* Right Main Workspace */}
      <div className="flex-1 min-w-0 flex flex-col">
        <Navbar
          pageTitle={currentNavItem.pageTitle}
          activeTab={activeTab}
          scenarioTag={scenarioTag}
          onScenarioChange={handleScenarioChange}
          pilotShops={pilotShops}
          activeShopInfo={activeShopInfo}
          currentUser={currentUser}
          onLogout={handleLogout}
          onOpenLogin={() => setAuthRequired(true)}
          onPasswordChanged={() => {
            setCurrentUser(null);
            setAuthRequired(true);
          }}
          onOpenAlertSettings={() => setAlertModalOpen(true)}
          onOpenTeamModal={() => setTeamModalOpen(true)}
          onOpenCapacityModal={() => setCapacityModalOpen(true)}
          darkMode={darkMode}
          onToggleDark={() => setDarkMode((d) => !d)}
          onRefreshAll={() => {
            if (backendError || !health) {
              loadAuthAndShops(false);
            }
            loadScenarioData();
            setRefreshTrigger((v) => v + 1);
          }}
          isRefreshing={loadingOverview || retryingConnection}
          onOpenUploadModal={() => setUploadModalOpen(true)}
          onSelectNotification={handleSelectNotification}
          refreshTrigger={refreshTrigger}
          reviewer={reviewer}
          onReviewerChange={(val) => {
            setReviewer(val);
            localStorage.setItem('ecomreview_reviewer', val);
          }}
          showToast={showToast}
        />

        <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 py-5 space-y-4">
          {backendError && (
            <div className="p-4 rounded-2xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800/80 flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-start gap-3 min-w-0">
                <div className="w-9 h-9 rounded-xl bg-rose-100 dark:bg-rose-900/60 text-rose-600 dark:text-rose-300 flex items-center justify-center shrink-0">
                  <ServerOff className="w-4 h-4" />
                </div>
                <div className="min-w-0">
                  <div className="text-sm font-bold text-rose-800 dark:text-rose-200">
                    Mất kết nối tới máy chủ Backend
                  </div>
                  <p className="text-xs text-rose-700 dark:text-rose-300 mt-0.5">
                    {backendError}
                  </p>
                </div>
              </div>
              <Button
                variant="danger"
                size="sm"
                disabled={retryingConnection || loadingOverview}
                onClick={() => {
                  loadAuthAndShops(false);
                  loadScenarioData();
                  setRefreshTrigger((v) => v + 1);
                }}
              >
                <RefreshCw
                  className={`w-3.5 h-3.5 ${
                    retryingConnection || loadingOverview ? 'animate-spin' : ''
                  }`}
                />
                <span>Thử kết nối lại</span>
              </Button>
            </div>
          )}

          <Suspense fallback={<LoadingState title="Đang tải màn hình..." />}>
            {userRole === 'admin' && activeTab.startsWith('admin-') && (
              <AdminConsoleTab
                activeSection={activeTab}
                onNavigateSection={handleSelectTab}
                onFailedJobsCountChange={setAdminFailedJobsCount}
                currentUser={currentUser}
                pilotShops={pilotShops}
                onShopsChanged={() => loadAuthAndShops(false)}
                onOpenCapacityModal={() => setCapacityModalOpen(true)}
                refreshTrigger={refreshTrigger}
                showToast={showToast}
              />
            )}

            {activeTab === 'shops' && userRole !== 'cskh' && userRole !== 'admin' && (
              <ShopHubTab
                pilotShops={pilotShops}
                onSelectShop={(slug) => {
                  handleScenarioChange(slug);
                  handleSelectTab('overview');
                }}
                onOpenCreateWizard={() => setCreateShopWizardOpen(true)}
                onOpenTeamModal={() => setTeamModalOpen(true)}
              />
            )}

            {activeTab === 'overview' && userRole !== 'cskh' && userRole !== 'admin' && (
              <OverviewTab
                overview={overview}
                scenarioTag={scenarioTag}
                shopInfo={activeShopInfo}
                userRole={userRole}
                loadingOverview={loadingOverview}
                loadError={loadError}
                onRetry={loadScenarioData}
                onAnalysisDone={loadScenarioData}
                darkMode={darkMode}
                onNavigateReviewsWithAspect={handleNavigateReviewsWithAspect}
                onNavigateTab={handleSelectTab}
                showToast={showToast}
              />
            )}

            {activeTab === 'insights' && userRole !== 'admin' && (
              <InsightsAlertsTab
                scenarioTag={scenarioTag}
                insights={insights}
                alerts={alerts}
                loading={loadingOverview}
                loadError={loadError}
                onRetry={loadScenarioData}
                userRole={userRole}
                onRefreshInsights={loadScenarioData}
                onOpenEvidence={handleOpenEvidence}
                showToast={showToast}
              />
            )}

            {activeTab === 'actions' && userRole !== 'cskh' && userRole !== 'admin' && (
              <ActionsTab
                scenarioTag={scenarioTag}
                shopInfo={activeShopInfo}
                actions={actions}
                loading={loadingOverview}
                loadError={loadError}
                onRetry={loadScenarioData}
                userRole={userRole}
                includeArchived={includeArchivedActions}
                onToggleIncludeArchived={setIncludeArchivedActions}
                onRefreshActions={loadScenarioData}
                onOpenEvidence={handleOpenEvidence}
                showToast={showToast}
              />
            )}

            {activeTab === 'reviews' && userRole !== 'admin' && (
              <ReviewsCskhTab
                scenarioTag={scenarioTag}
                shopInfo={activeShopInfo}
                userRole={userRole}
                currentUser={currentUser}
                initialAspect={selectedReviewAspect}
                onClearInitialAspect={() => setSelectedReviewAspect('')}
                focusReviewId={focusReviewId}
                onClearFocusReviewId={() => setFocusReviewId('')}
                onOpenUploadModal={
                  userRole === 'cskh' ? undefined : () => setUploadModalOpen(true)
                }
                showToast={showToast}
                refreshTrigger={refreshTrigger}
              />
            )}
          </Suspense>
        </main>

        <footer className="border-t border-slate-200/70 dark:border-slate-800/80 py-3.5 px-4 sm:px-6 text-xs text-slate-400">
          <div className="max-w-6xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-2">
            <span>
              <strong>EcomReview AI</strong> — Hệ thống phân tích phản hồi tiếng Việt & lập kế hoạch Marketing cho doanh nghiệp nhỏ
            </span>
            <span>Dữ liệu xác thực 100% từ CSDL • Kiểm định an toàn tự động</span>
          </div>
        </footer>
      </div>

      <Suspense fallback={null}>
        {/* Ground-Truth Evidence Drill-Down Modal */}
        <EvidenceModal
          isOpen={evidenceModal.isOpen}
          onClose={() => setEvidenceModal((prev) => ({ ...prev, isOpen: false }))}
          scenarioTag={scenarioTag}
          reviewIds={evidenceModal.reviewIds}
          contextTitle={evidenceModal.contextTitle}
          userRole={userRole}
          onAssigned={() => setRefreshTrigger((v) => v + 1)}
          showToast={showToast}
        />

        {/* Upload New Review Modal */}
        <UploadModal
          isOpen={uploadModalOpen}
          onClose={() => setUploadModalOpen(false)}
          scenarioTag={scenarioTag}
          shopInfo={activeShopInfo}
          onSuccess={() => {
            loadScenarioData();
            setRefreshTrigger((v) => v + 1);
          }}
          showToast={showToast}
        />

        {/* Outbound Alert Settings Modal */}
        <AlertSettingsModal
          isOpen={alertModalOpen}
          onClose={() => setAlertModalOpen(false)}
          scenarioTag={scenarioTag}
          shopInfo={activeShopInfo}
          onSaved={loadAuthAndShops}
          showToast={showToast}
        />

        {/* Team & Workspace Management Modal */}
        <TeamManagementModal
          isOpen={teamModalOpen}
          onClose={() => setTeamModalOpen(false)}
          pilotShops={pilotShops}
          activeScenarioTag={scenarioTag}
          currentUser={currentUser}
          onWorkspaceChanged={loadAuthAndShops}
          showToast={showToast}
        />

        {/* Create Independent Shop 3-Step Wizard Modal */}
        <CreateShopWizardModal
          isOpen={createShopWizardOpen}
          onClose={() => setCreateShopWizardOpen(false)}
          onCreated={async (created) => {
            await loadAuthAndShops(false);
            if (created?.slug) {
              handleScenarioChange(created.slug);
              handleSelectTab('overview');
            }
          }}
          showToast={showToast}
        />

        {/* System & Model Capacity Modal */}
        <SystemCapacityModal
          isOpen={capacityModalOpen}
          onClose={() => setCapacityModalOpen(false)}
          scenarioTag={scenarioTag}
          showToast={showToast}
        />
      </Suspense>

      {/* Calm Slide-Up Toast Notification */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 max-w-md animate-slide-up">
          <div
            className={`px-4 py-3 rounded-2xl shadow-xl border flex items-center justify-between gap-3 text-xs font-semibold ${
              toast.type === 'error'
                ? 'bg-rose-600 text-white border-rose-500'
                : toast.type === 'success'
                ? 'bg-emerald-600 text-white border-emerald-500'
                : 'bg-slate-900 text-white dark:bg-slate-800 dark:text-slate-100 border-slate-700'
            }`}
          >
            <div className="flex items-center gap-2.5">
              {toast.type === 'error' ? (
                <AlertCircle className="w-4 h-4 shrink-0" />
              ) : toast.type === 'success' ? (
                <CheckCircle2 className="w-4 h-4 shrink-0" />
              ) : (
                <Info className="w-4 h-4 shrink-0" />
              )}
              <span>{toast.message}</span>
            </div>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="p-0.5 rounded hover:bg-white/20 shrink-0"
              aria-label="Đóng thông báo"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
