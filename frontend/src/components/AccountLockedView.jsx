import React from 'react';
import { ShieldAlert, Lock, Store, ArrowLeft, Mail, UserCheck } from 'lucide-react';
import { Button, Badge } from './ui';

export default function AccountLockedView({ lockInfo, onBackToLogin }) {
  const scope = lockInfo?.scope || 'account';
  const isShopLock = scope === 'shop';
  const isOwnerCascade = scope === 'owner_cascade';

  const title =
    lockInfo?.title ||
    (isShopLock
      ? 'Gian hàng hiện đang bị tạm khóa'
      : isOwnerCascade
      ? 'Tài khoản CSKH tạm khóa theo Chủ shop'
      : 'Tài khoản đã bị tạm khóa');

  const subtitle = isShopLock
    ? 'Không gian làm việc của gian hàng bạn phụ trách hiện đã bị Quản trị viên tạm ngưng hoạt động.'
    : isOwnerCascade
    ? 'Tài khoản Chủ shop (Owner) quản lý bạn đang bị tạm khóa, nên các tài khoản CSKH liên kết cũng tạm thời bị khóa.'
    : 'Quyền truy cập vào cổng vận hành EcomReview AI của tài khoản này hiện đã bị Quản trị viên tạm khóa.';

  const reason =
    lockInfo?.reason ||
    'Vui lòng liên hệ Quản trị viên hệ thống để biết thêm chi tiết và được hỗ trợ mở khóa.';

  const lockedShops = Array.isArray(lockInfo?.locked_shops) ? lockInfo.locked_shops : [];
  const roleLabel = lockInfo?.role ? String(lockInfo.role).toUpperCase() : '';

  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-50 dark:bg-slate-950 px-4 py-10">
      <div className="w-full max-w-md rounded-3xl bg-white dark:bg-slate-900 border border-rose-200/90 dark:border-rose-900/70 shadow-xl p-7 space-y-5">
        <div className="text-center space-y-2.5">
          <div className="w-14 h-14 mx-auto rounded-2xl bg-rose-600 text-white flex items-center justify-center shadow-lg shadow-rose-500/30">
            {isShopLock ? (
              <Store className="w-7 h-7" />
            ) : (
              <ShieldAlert className="w-7 h-7" />
            )}
          </div>
          <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800/70 text-[11px] font-bold uppercase tracking-wider text-rose-700 dark:text-rose-300">
            <Lock className="w-3 h-3" />
            <span>Truy cập bị khóa</span>
          </div>
          <h1 className="text-xl font-bold text-slate-900 dark:text-white">{title}</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">{subtitle}</p>
        </div>

        {(lockInfo?.email || roleLabel) && (
          <div className="p-3.5 rounded-2xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200/80 dark:border-slate-700/70 flex items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 min-w-0 text-slate-700 dark:text-slate-200 font-medium">
              <Mail className="w-4 h-4 text-slate-400 shrink-0" />
              <span className="truncate">{lockInfo.email}</span>
            </div>
            {roleLabel && <Badge tone="danger">{roleLabel}</Badge>}
          </div>
        )}

        {isOwnerCascade && lockInfo?.locked_by_owner_email && (
          <div className="p-3 rounded-2xl bg-amber-50/80 dark:bg-amber-950/30 border border-amber-200/80 dark:border-amber-800/60 flex items-center gap-2 text-xs text-amber-800 dark:text-amber-200">
            <UserCheck className="w-4 h-4 shrink-0" />
            <span>
              Chủ shop quản lý: <strong>{lockInfo.locked_by_owner_email}</strong>
            </span>
          </div>
        )}

        {lockedShops.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Gian hàng đang bị tạm khóa
            </div>
            <div className="space-y-1.5">
              {lockedShops.map((shop) => (
                <div
                  key={shop.slug}
                  className="px-3 py-2 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700 flex items-center justify-between gap-2 text-xs"
                >
                  <span className="font-semibold text-slate-800 dark:text-slate-100 truncate">
                    {shop.name || shop.slug}
                  </span>
                  <Badge tone="neutral">{shop.slug}</Badge>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="p-4 rounded-2xl bg-rose-50/80 dark:bg-rose-950/30 border border-rose-200/80 dark:border-rose-800/60 space-y-1">
          <div className="text-[11px] font-bold uppercase tracking-wide text-rose-700 dark:text-rose-300">
            Lý do từ Quản trị viên
          </div>
          <p className="text-xs sm:text-sm text-rose-900 dark:text-rose-100 leading-relaxed whitespace-pre-line">
            {reason}
          </p>
        </div>

        <Button
          type="button"
          variant="primary"
          size="md"
          onClick={onBackToLogin}
          className="w-full justify-center h-10"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Quay lại trang đăng nhập</span>
        </Button>

        <p className="text-[11px] text-center text-slate-400 leading-relaxed">
          Nếu bạn cho rằng đây là nhầm lẫn hoặc cần kích hoạt lại tài khoản, vui lòng liên hệ Quản
          trị viên hệ thống.
        </p>
      </div>
    </div>
  );
}

// CreBy: MenBoyBMN
