import React, { useState, useRef, useEffect } from 'react';
import {
  FileSpreadsheet,
  FileText,
  Sun,
  Moon,
  Settings,
  RefreshCw,
  UploadCloud,
  MoreHorizontal,
  BellRing,
  LogOut,
  Users,
  Cpu,
  KeyRound,
  LogIn,
} from 'lucide-react';
import { SCENARIO_OPTIONS, getShopTypeMeta } from '../constants/taxonomy';
import {
  api,
  IS_PRODUCTION_APP,
  getConnectionConfig,
  setConnectionConfig,
} from '../api/client';
import { Button, Modal, Badge, PasswordInput } from './ui';
import { ROLE_META } from './Sidebar';
import NotificationBell from './NotificationBell';
import ShopTypeIcon from './ShopTypeIcon';

export default function Navbar({
  pageTitle,
  activeTab = 'overview',
  scenarioTag,
  onScenarioChange,
  pilotShops = [],
  activeShopInfo = null,
  currentUser = null,
  onLogout,
  onOpenLogin,
  onPasswordChanged,
  onOpenAlertSettings,
  onOpenTeamModal,
  onOpenCapacityModal,
  darkMode,
  onToggleDark,
  onRefreshAll,
  isRefreshing = false,
  onOpenUploadModal,
  onSelectNotification,
  refreshTrigger = 0,
  reviewer,
  onReviewerChange,
  showToast,
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [pwModalOpen, setPwModalOpen] = useState(false);
  const [currentPw, setCurrentPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [confirmPw, setConfirmPw] = useState('');
  const [changingPw, setChangingPw] = useState(false);
  const [reviewerInput, setReviewerInput] = useState(reviewer);
  const [apiKeyInput, setApiKeyInput] = useState(
    () => localStorage.getItem('ecomreview_api_key') || ''
  );
  const [apiBaseUrlInput, setApiBaseUrlInput] = useState(
    () => getConnectionConfig().baseUrl
  );
  const menuRef = useRef(null);

  useEffect(() => {
    if (settingsOpen) {
      const cfg = getConnectionConfig();
      setReviewerInput(reviewer);
      setApiKeyInput(localStorage.getItem('ecomreview_api_key') || '');
      setApiBaseUrlInput(cfg.baseUrl);
    }
  }, [settingsOpen, reviewer]);

  useEffect(() => {
    const handleClickOutside = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        setMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const handleSaveSettings = (e) => {
    e.preventDefault();
    const finalReviewer = reviewerInput.trim() || 'chu_shop_aomua';
    localStorage.setItem('ecomreview_api_key', apiKeyInput.trim());
    localStorage.setItem('ecomreview_reviewer', finalReviewer);
    setConnectionConfig({
      baseUrl: apiBaseUrlInput,
    });
    onReviewerChange(finalReviewer);
    setSettingsOpen(false);
    onRefreshAll();
    if (showToast) {
      showToast('Đã lưu cấu hình kết nối máy chủ Backend và người phê duyệt.', 'success');
    }
  };

  const handleExport = async (format) => {
    setMenuOpen(false);
    try {
      await api.downloadReport(scenarioTag, format);
    } catch (err) {
      if (showToast) {
        showToast(
          err.message || 'Không thể tải báo cáo. Vui lòng kiểm tra X-API-Key trong Cài đặt.',
          'error'
        );
      }
    }
  };

  const handleChangePassword = async (e) => {
    e.preventDefault();
    if (newPw.length < 8) {
      showToast?.('Mật khẩu mới phải có ít nhất 8 ký tự.', 'error');
      return;
    }
    if (newPw !== confirmPw) {
      showToast?.('Mật khẩu xác nhận không khớp.', 'error');
      return;
    }
    try {
      setChangingPw(true);
      await api.changePassword(currentPw, newPw);
      setPwModalOpen(false);
      setCurrentPw('');
      setNewPw('');
      setConfirmPw('');
      showToast?.('Đã đổi mật khẩu thành công. Vui lòng đăng nhập lại.', 'success');
      onPasswordChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể đổi mật khẩu.', 'error');
    } finally {
      setChangingPw(false);
    }
  };

  const normRole = String(currentUser?.role || 'owner').toLowerCase();
  const isCskhOnly = normRole === 'cskh';
  const isAdminRole = normRole === 'admin';
  const isAdminConsole = isAdminRole || String(activeTab || '').startsWith('admin');
  const isShopHubView = activeTab === 'shops';
  const activeShopTypeMeta = activeShopInfo
    ? getShopTypeMeta(activeShopInfo.shop_type || activeShopInfo.platforms?.[0])
    : null;
  const roleMeta = ROLE_META[normRole] || ROLE_META.owner;
  const selectorOptions =
    pilotShops.length > 0
      ? pilotShops.map((s) => ({ value: s.slug, label: `${s.name} (${s.slug})` }))
      : IS_PRODUCTION_APP || currentUser?.auth_type === 'jwt'
      ? scenarioTag
        ? [{ value: scenarioTag, label: scenarioTag }]
        : []
      : SCENARIO_OPTIONS;

  return (
    <>
      <header className="sticky top-0 z-20 h-14 bg-white/90 dark:bg-slate-900/90 backdrop-blur border-b border-slate-200/80 dark:border-slate-800 px-4 sm:px-6 flex items-center justify-between gap-3">
        {/* Left: Role Badge + Current Page Title */}
        <div className="flex items-center gap-2.5 min-w-0">
          <Badge tone={roleMeta.tone} className="hidden sm:inline-flex">
            {roleMeta.badge}
          </Badge>
          <h1 className="text-base sm:text-lg font-bold text-slate-900 dark:text-white truncate min-w-0">
            {pageTitle}
          </h1>
        </div>

        {/* Right: Compact Scenario Selector + Primary Action + Overflow Menu */}
        <div className="flex items-center gap-2 shrink-0">
          {!isAdminConsole && !isShopHubView && selectorOptions.length > 0 && (
            <>
              {activeShopTypeMeta && (
                <span
                  className={`hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold border ${activeShopTypeMeta.badgeClass}`}
                >
                  <ShopTypeIcon
                    shopType={activeShopInfo?.shop_type || activeShopInfo?.platforms?.[0]}
                    size="xs"
                  />
                  <span>{activeShopTypeMeta.label}</span>
                </span>
              )}
              <label className="sr-only" htmlFor="scenario-select">
                Chọn gian hàng
              </label>
              <select
                id="scenario-select"
                value={scenarioTag}
                onChange={(e) => onScenarioChange(e.target.value)}
                className="h-9 max-w-[210px] sm:max-w-[260px] truncate text-xs sm:text-sm font-medium rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 px-3 focus:outline-none focus:ring-2 focus:ring-indigo-500 transition"
              >
                {selectorOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </>
          )}

          {!isCskhOnly && !isAdminConsole && !isShopHubView && (
            <Button
              variant="secondary"
              size="md"
              onClick={onOpenUploadModal}
              className="hidden xl:inline-flex"
            >
              <UploadCloud className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
              <span>Nạp đánh giá</span>
            </Button>
          )}

          {isAdminConsole && (
            <Button
              variant="secondary"
              size="md"
              disabled={isRefreshing}
              onClick={onRefreshAll}
              title="Làm mới dữ liệu hệ thống"
            >
              <RefreshCw
                className={`w-4 h-4 text-indigo-600 dark:text-indigo-400 ${
                  isRefreshing ? 'animate-spin' : ''
                }`}
              />
              <span className="hidden sm:inline">Làm mới</span>
            </Button>
          )}

          {/* Notification Bell (Owner <-> CSKH) */}
          <NotificationBell
            currentUser={currentUser}
            onSelectNotification={onSelectNotification}
            refreshTrigger={refreshTrigger}
          />

          {/* Overflow Menu "Thêm" */}
          <div className="relative" ref={menuRef}>
            <Button
              variant="secondary"
              size="md"
              onClick={() => setMenuOpen((v) => !v)}
              aria-label="Tác vụ khác"
              title="Xuất báo cáo, cài đặt và giao diện"
            >
              <MoreHorizontal className="w-4 h-4" />
              <span className="hidden sm:inline">Thêm</span>
            </Button>

            {menuOpen && (
              <div className="absolute right-0 mt-2 w-60 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xl py-1.5 z-40 text-xs font-medium animate-fade-in">
                {currentUser?.auth_type === 'jwt' && (
                  <div className="px-3.5 py-2 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-800 dark:text-slate-100 truncate">
                      {currentUser.full_name || currentUser.email}
                    </span>
                    <Badge
                      tone={
                        currentUser.role === 'admin'
                          ? 'danger'
                          : currentUser.role === 'owner'
                          ? 'info'
                          : 'neutral'
                      }
                    >
                      {String(currentUser.role || 'owner').toUpperCase()}
                    </Badge>
                  </div>
                )}

                {!isCskhOnly && !isAdminConsole && !isShopHubView && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenUploadModal();
                    }}
                    className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 xl:hidden"
                  >
                    <UploadCloud className="w-4 h-4 text-indigo-500" />
                    <span>Nạp đánh giá mới</span>
                  </button>
                )}

                {!isCskhOnly && !isAdminConsole && !isShopHubView && (
                  <>
                    <button
                      type="button"
                      onClick={() => handleExport('xlsx')}
                      className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <FileSpreadsheet className="w-4 h-4 text-emerald-600" />
                      <span>Tải báo cáo Excel (.xlsx)</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => handleExport('html')}
                      className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <FileText className="w-4 h-4 text-indigo-500" />
                      <span>Mở báo cáo in ấn (HTML)</span>
                    </button>

                    <div className="my-1 border-t border-slate-100 dark:border-slate-800" />
                  </>
                )}

                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onRefreshAll();
                  }}
                  className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <RefreshCw className={`w-4 h-4 text-slate-400 ${isRefreshing ? 'animate-spin' : ''}`} />
                  <span>Làm mới dữ liệu</span>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onToggleDark();
                  }}
                  className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  {darkMode ? (
                    <>
                      <Sun className="w-4 h-4 text-amber-400" />
                      <span>Chuyển sang nền Sáng</span>
                    </>
                  ) : (
                    <>
                      <Moon className="w-4 h-4 text-slate-500" />
                      <span>Chuyển sang nền Tối</span>
                    </>
                  )}
                </button>

                {!isCskhOnly && !isAdminConsole && onOpenAlertSettings && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenAlertSettings();
                    }}
                    className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <BellRing className="w-4 h-4 text-amber-500" />
                    <span>Cảnh báo, Sàn & Brand Voice</span>
                  </button>
                )}

                {!isCskhOnly && !isAdminConsole && onOpenTeamModal && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenTeamModal();
                    }}
                    className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <Users className="w-4 h-4 text-indigo-500" />
                    <span>Đội ngũ CSKH & Gian hàng</span>
                  </button>
                )}

                {!isCskhOnly && onOpenCapacityModal && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenCapacityModal();
                    }}
                    className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <Cpu className="w-4 h-4 text-emerald-500" />
                    <span>Năng lực & Giới hạn hệ thống</span>
                  </button>
                )}

                {!IS_PRODUCTION_APP && (
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      setSettingsOpen(true);
                    }}
                    className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <Settings className="w-4 h-4 text-slate-400" />
                    <span>Cài đặt người duyệt ({reviewer})</span>
                  </button>
                )}

                {currentUser?.auth_type === 'jwt' ? (
                  <>
                    <div className="my-1 border-t border-slate-100 dark:border-slate-800" />
                    <button
                      type="button"
                      onClick={() => {
                        setMenuOpen(false);
                        setPwModalOpen(true);
                      }}
                      className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <KeyRound className="w-4 h-4 text-indigo-500" />
                      <span>Đổi mật khẩu</span>
                    </button>
                    {onLogout && (
                      <button
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          onLogout();
                        }}
                        className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40"
                      >
                        <LogOut className="w-4 h-4" />
                        <span>Đăng xuất ({currentUser.full_name})</span>
                      </button>
                    )}
                  </>
                ) : (
                  onOpenLogin && (
                    <>
                      <div className="my-1 border-t border-slate-100 dark:border-slate-800" />
                      <button
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          onOpenLogin();
                        }}
                        className="w-full px-3.5 py-2 flex items-center gap-2.5 text-left text-indigo-600 dark:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/40"
                      >
                        <LogIn className="w-4 h-4" />
                        <span>Đăng nhập / Đăng ký tài khoản</span>
                      </button>
                    </>
                  )
                )}
              </div>
            )}
          </div>
        </div>
      </header>

      {/* Reviewer & API Key Settings Modal */}
      <Modal
        isOpen={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="Cài đặt người phê duyệt & kết nối"
        subtitle="Cấu hình địa chỉ máy chủ Backend, mã bảo mật API và người phê duyệt"
        icon={Settings}
        maxWidth="max-w-md"
      >
        <form onSubmit={handleSaveSettings} className="space-y-4 text-sm">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Địa chỉ máy chủ Backend (API Base URL)
            </label>
            <input
              type="text"
              value={apiBaseUrlInput}
              onChange={(e) => setApiBaseUrlInput(e.target.value)}
              placeholder="Để trống (dùng proxy) hoặc http://127.0.0.1:8000"
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <p className="text-xs text-slate-400 mt-1">
              Điền địa chỉ đầy đủ nếu Frontend được tách chạy ở cổng/tên miền khác Backend.
            </p>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Tên người duyệt kế hoạch
            </label>
            <input
              type="text"
              value={reviewerInput}
              onChange={(e) => setReviewerInput(e.target.value)}
              placeholder="chu_shop_aomua"
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <p className="text-xs text-slate-400 mt-1">
              Tên này sẽ được lưu kèm mỗi lần bạn bấm Duyệt, Sửa hoặc Từ chối hành động.
            </p>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Mã bảo mật API (Tùy chọn)
            </label>
            <PasswordInput
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder="Để trống nếu chạy nội bộ"
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setSettingsOpen(false)}>
              Đóng
            </Button>
            <Button type="submit" variant="primary" size="sm">
              Lưu cài đặt
            </Button>
          </div>
        </form>
      </Modal>

      {/* Change Password Modal */}
      <Modal
        isOpen={pwModalOpen}
        onClose={() => setPwModalOpen(false)}
        title="Đổi mật khẩu tài khoản"
        subtitle="Mọi phiên đăng nhập cũ sẽ được thu hồi sau khi đổi mật khẩu"
        icon={KeyRound}
        maxWidth="max-w-md"
      >
        <form onSubmit={handleChangePassword} className="space-y-3.5 text-sm">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Mật khẩu hiện tại
            </label>
            <PasswordInput
              required
              autoComplete="current-password"
              value={currentPw}
              onChange={(e) => setCurrentPw(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Mật khẩu mới (tối thiểu 8 ký tự)
            </label>
            <PasswordInput
              required
              minLength={8}
              autoComplete="new-password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Xác nhận mật khẩu mới
            </label>
            <PasswordInput
              required
              minLength={8}
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setPwModalOpen(false)}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" size="sm" disabled={changingPw}>
              {changingPw ? 'Đang cập nhật...' : 'Cập nhật mật khẩu'}
            </Button>
          </div>
        </form>
      </Modal>
    </>
  );
}

// CreBy: MenBoyBMN
