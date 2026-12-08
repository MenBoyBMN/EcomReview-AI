import React from 'react';
import {
  LayoutDashboard,
  Lightbulb,
  Megaphone,
  MessageSquareText,
  ShieldCheck,
  Users,
  Store,
  AlertTriangle,
  Cpu,
  FileClock,
  Loader2,
} from 'lucide-react';
import { getShopTypeMeta } from '../constants/taxonomy';
import ShopTypeIcon from './ShopTypeIcon';
import { Badge } from './ui';

export const ROLE_META = {
  admin: {
    badge: 'ADMIN',
    title: 'Quản trị hệ thống',
    subtitle: 'Quản trị nền tảng',
    tone: 'danger',
    bannerClass:
      'bg-rose-50/80 dark:bg-rose-950/30 border-rose-200/80 dark:border-rose-800/60',
  },
  owner: {
    badge: 'OWNER',
    title: 'Chủ shop / Agency',
    subtitle: 'Vận hành & Phê duyệt',
    tone: 'info',
    bannerClass:
      'bg-indigo-50/80 dark:bg-indigo-950/30 border-indigo-200/80 dark:border-indigo-800/60',
  },
  cskh: {
    badge: 'CSKH',
    title: 'Chăm sóc khách hàng',
    subtitle: 'Xử lý phản hồi G1–G6',
    tone: 'success',
    bannerClass:
      'bg-emerald-50/80 dark:bg-emerald-950/30 border-emerald-200/80 dark:border-emerald-800/60',
  },
};

export const NAV_ITEMS = [
  {
    id: 'admin-overview',
    label: 'Tổng quan hệ thống',
    pageTitle: 'Tổng quan Hệ thống (Admin)',
    icon: ShieldCheck,
    roles: ['admin'],
  },
  {
    id: 'admin-users',
    label: 'Tài khoản & Phân quyền',
    pageTitle: 'Quản lý Tài khoản & Phân quyền',
    icon: Users,
    roles: ['admin'],
  },
  {
    id: 'admin-tenants',
    label: 'Gian hàng & Hạn mức',
    pageTitle: 'Quản lý Gian hàng & Hạn mức',
    icon: Store,
    roles: ['admin'],
  },
  {
    id: 'admin-jobs',
    label: 'Hàng đợi & Sự cố',
    pageTitle: 'Hàng đợi Tác vụ & Sự cố (DLQ)',
    icon: AlertTriangle,
    roles: ['admin'],
  },
  {
    id: 'admin-ai',
    label: 'Động cơ AI & Nền tảng',
    pageTitle: 'Cấu hình Động cơ AI & Nền tảng',
    icon: Cpu,
    roles: ['admin'],
  },
  {
    id: 'admin-audit',
    label: 'Nhật ký kiểm toán',
    pageTitle: 'Nhật ký Kiểm toán Toàn hệ thống',
    icon: FileClock,
    roles: ['admin'],
  },
  {
    id: 'shops',
    label: 'Danh sách Gian hàng',
    pageTitle: 'Trung tâm Gian hàng',
    icon: Store,
    roles: ['owner'],
  },
  {
    id: 'overview',
    label: 'Tổng quan',
    pageTitle: 'Tổng quan gian hàng',
    icon: LayoutDashboard,
    roles: ['owner'],
  },
  {
    id: 'insights',
    label: 'Phát hiện chính',
    pageTitle: 'Phát hiện & Cảnh báo sớm',
    icon: Lightbulb,
    roles: ['owner', 'cskh'],
  },
  {
    id: 'actions',
    label: 'Kế hoạch hành động',
    pageTitle: 'Kế hoạch hành động',
    icon: Megaphone,
    roles: ['owner'],
  },
  {
    id: 'reviews',
    label: 'Đánh giá & CSKH',
    pageTitle: 'Kho đánh giá & Trợ lý CSKH',
    icon: MessageSquareText,
    roles: ['owner', 'cskh'],
  },
];

const ROLE_TAB_ORDER = {
  admin: [
    'admin-overview',
    'admin-users',
    'admin-tenants',
    'admin-jobs',
    'admin-ai',
    'admin-audit',
  ],
  owner: ['shops', 'overview', 'insights', 'actions', 'reviews'],
  cskh: ['reviews', 'insights'],
};

export function getNavItemsForRole(role = 'owner') {
  const normRole = String(role || 'owner').toLowerCase();
  const order = ROLE_TAB_ORDER[normRole] || ROLE_TAB_ORDER.owner;
  const byId = new Map(NAV_ITEMS.map((item) => [item.id, item]));
  return order
    .map((id) => byId.get(id))
    .filter((item) => item && item.roles.includes(normRole));
}

export function getDefaultTabForRole(role = 'owner') {
  const normRole = String(role || 'owner').toLowerCase();
  if (normRole === 'admin') return 'admin-overview';
  if (normRole === 'cskh') return 'reviews';
  return 'shops';
}

export default function Sidebar({
  activeTab,
  onSelectTab,
  userRole = 'owner',
  currentUser = null,
  activeShopInfo = null,
  insightsCount = 0,
  pendingActionsCount = 0,
  actionsCount = 0,
  reviewsBadgeCount = 0,
  adminFailedJobsCount = 0,
  health,
  loadingHealth = false,
}) {
  const isHealthy = health?.status === 'healthy';
  const normRole = String(userRole || 'owner').toLowerCase();
  const roleMeta = ROLE_META[normRole] || ROLE_META.owner;
  const visibleItems = getNavItemsForRole(normRole);

  return (
    <aside className="w-16 xl:w-64 shrink-0 bg-white dark:bg-slate-900 border-r border-slate-200/90 dark:border-slate-800 flex flex-col justify-between sticky top-0 h-screen z-30 select-none">
      {/* Top: Brand + Role Identity + Nav */}
      <div>
        {/* Brand Header */}
        <div className="h-14 px-3 xl:px-5 border-b border-slate-200/80 dark:border-slate-800 flex items-center gap-3">
          <img
            src="/logo.svg"
            alt="EcomReview AI Logo"
            className="w-9 h-9 rounded-xl shadow-sm shadow-indigo-500/20 shrink-0 mx-auto xl:mx-0 select-none"
          />
          <div className="hidden xl:block min-w-0">
            <div className="text-sm font-bold text-slate-900 dark:text-white leading-tight">
              EcomReview AI
            </div>
            <div className="text-xs text-slate-500 dark:text-slate-400">
              Phân tích & CSKH TMĐT
            </div>
          </div>
        </div>

        {/* Role Workspace Identity Card */}
        <div className="px-2 xl:px-3 pt-3">
          <div
            title={`${roleMeta.title} — ${roleMeta.subtitle}`}
            className={`rounded-xl border px-2 py-2 xl:px-3 xl:py-2.5 flex items-center justify-center xl:justify-between gap-2 ${roleMeta.bannerClass}`}
          >
            <div className="hidden xl:block min-w-0">
              <div className="text-xs font-bold text-slate-900 dark:text-white truncate">
                {currentUser?.full_name || roleMeta.title}
              </div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                {roleMeta.subtitle}
              </div>
            </div>
            <Badge tone={roleMeta.tone}>{roleMeta.badge}</Badge>
          </div>
          {activeShopInfo && normRole !== 'admin' && activeTab !== 'shops' && (
            <div className="hidden xl:flex items-center justify-between gap-2 mt-2 px-2.5 py-1.5 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200/80 dark:border-slate-700/70 text-[11px]">
              <div className="flex items-center gap-1.5 min-w-0">
                <ShopTypeIcon
                  shopType={activeShopInfo.shop_type || activeShopInfo.platforms?.[0]}
                  size="sm"
                />
                <span className="font-semibold text-slate-800 dark:text-slate-100 truncate">
                  {activeShopInfo.name}
                </span>
              </div>
              <span
                className={`px-2 py-0.5 rounded-full border font-semibold shrink-0 ${
                  getShopTypeMeta(activeShopInfo.shop_type || activeShopInfo.platforms?.[0])
                    .badgeClass
                }`}
              >
                {
                  getShopTypeMeta(activeShopInfo.shop_type || activeShopInfo.platforms?.[0])
                    .shortLabel
                }
              </span>
            </div>
          )}
        </div>

        {/* Navigation Links */}
        <nav className="p-2 xl:p-3 space-y-1" aria-label="Điều hướng chính">
          {visibleItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            const badgeVal =
              item.id === 'insights'
                ? insightsCount
                : item.id === 'actions'
                ? pendingActionsCount || actionsCount
                : item.id === 'reviews'
                ? reviewsBadgeCount
                : item.id === 'admin-jobs'
                ? adminFailedJobsCount
                : 0;
            const isPendingBadge =
              (item.id === 'actions' && pendingActionsCount > 0) ||
              (item.id === 'reviews' && reviewsBadgeCount > 0) ||
              (item.id === 'admin-jobs' && adminFailedJobsCount > 0);

            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectTab(item.id)}
                title={item.label}
                className={`w-full flex items-center justify-center xl:justify-between gap-2 px-2.5 xl:px-3.5 py-2.5 rounded-xl text-sm font-medium transition-colors ${
                  active
                    ? 'bg-indigo-50 dark:bg-indigo-950/70 text-indigo-700 dark:text-indigo-300 font-semibold'
                    : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100/80 dark:hover:bg-slate-800/60 hover:text-slate-900 dark:hover:text-white'
                }`}
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <Icon
                    className={`w-4 h-4 shrink-0 ${
                      active
                        ? 'text-indigo-600 dark:text-indigo-400'
                        : 'text-slate-400 dark:text-slate-500'
                    }`}
                  />
                  <span className="hidden xl:inline whitespace-nowrap">{item.label}</span>
                </div>

                {badgeVal > 0 && (
                  <span
                    className={`hidden xl:inline-flex items-center justify-center px-2 py-0.5 rounded-full text-xs font-semibold tabular-nums shrink-0 ${
                      isPendingBadge
                        ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                        : active
                        ? 'bg-indigo-100 text-indigo-700 dark:bg-indigo-900/80 dark:text-indigo-200'
                        : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400'
                    }`}
                  >
                    {badgeVal}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Bottom: Compact Connection Status */}
      <div className="p-2 xl:p-3 border-t border-slate-200/80 dark:border-slate-800">
        <div
          title={
            loadingHealth && !health
              ? 'Đang kiểm tra kết nối tới máy chủ Backend...'
              : isHealthy
              ? `Máy chủ Backend sẵn sàng • Cơ sở dữ liệu: ${health.database_backend?.toUpperCase()} • Tổng ${health.total_reviews_in_db} đánh giá`
              : 'Không thể kết nối tới máy chủ Backend. Hãy kiểm tra dịch vụ API đã bật chưa.'
          }
          className="flex items-center justify-center xl:justify-start gap-2.5 px-2.5 py-2 rounded-xl bg-slate-50 dark:bg-slate-800/60 text-xs text-slate-600 dark:text-slate-300"
        >
          {loadingHealth && !health ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin text-indigo-500 shrink-0" />
          ) : (
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                isHealthy ? 'bg-emerald-500' : 'bg-rose-500'
              }`}
            />
          )}
          <div className="hidden xl:block min-w-0 truncate">
            <span className="font-semibold">
              {loadingHealth && !health
                ? 'Đang kết nối Backend...'
                : isHealthy
                ? 'Backend sẵn sàng'
                : 'Lỗi kết nối Backend'}
            </span>
            {isHealthy && (
              <span className="text-slate-400 dark:text-slate-500 ml-1">
                ({health.total_reviews_in_db} mẫu)
              </span>
            )}
          </div>
        </div>
      </div>
    </aside>
  );
}

// CreBy: MenBoyBMN
