import React, { useMemo, useState } from 'react';
import { Store, PlusCircle, Lock, Unlock, Search, PlugZap } from 'lucide-react';
import { api } from '../../api/client';
import { ALL_CHANNELS, INDUSTRY_FALLBACK_OPTIONS } from '../../constants/taxonomy';
import { Card, SectionHeader, Button, Badge, EmptyState, LoadingState, Modal } from '../ui';

export default function AdminTenantsSection({
  tenants = [],
  industries = [],
  loading = false,
  onDataChanged,
  onShopsChanged,
  showToast,
}) {
  const [shopName, setShopName] = useState('');
  const [shopSlug, setShopSlug] = useState('');
  const [industry, setIndustry] = useState('raincoat');
  const [shopPlatforms, setShopPlatforms] = useState(['shopee', 'tiktok']);
  const [creatingShop, setCreatingShop] = useState(false);

  const [statusFilter, setStatusFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  // Lock shop modal with optional reason
  const [lockShopTarget, setLockShopTarget] = useState(null);
  const [lockShopReason, setLockShopReason] = useState('');
  const [savingShopLock, setSavingShopLock] = useState(false);

  const filteredTenants = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return tenants.filter((t) => {
      if (statusFilter === 'active' && !t.is_active) return false;
      if (statusFilter === 'inactive' && t.is_active) return false;
      if (q) {
        const hay = `${t.name || ''} ${t.slug || ''} ${t.industry || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [tenants, statusFilter, searchQuery]);

  const togglePlatform = (plat) => {
    setShopPlatforms((prev) =>
      prev.includes(plat) ? prev.filter((p) => p !== plat) : [...prev, plat]
    );
  };

  const handleCreateShop = async (e) => {
    e.preventDefault();
    const cleanName = shopName.trim();
    const derivedSlug = (shopSlug || cleanName)
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '_')
      .replace(/^_+|_+$/g, '')
      .slice(0, 64);
    if (cleanName.length < 2 || derivedSlug.length < 2) {
      showToast?.('Tên và mã slug gian hàng phải có tối thiểu 2 ký tự.', 'error');
      return;
    }
    try {
      setCreatingShop(true);
      await api.createAdminShop({
        slug: derivedSlug,
        name: cleanName,
        industry,
        platforms: shopPlatforms.length > 0 ? shopPlatforms : ['shopee', 'tiktok'],
      });
      setShopName('');
      setShopSlug('');
      showToast?.(`Đã khởi tạo gian hàng '${cleanName}' (${derivedSlug}).`, 'success');
      await onDataChanged?.();
      await onShopsChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo gian hàng mới', 'error');
    } finally {
      setCreatingShop(false);
    }
  };

  const handleToggleShopStatus = async (shop) => {
    if (shop.is_active) {
      setLockShopTarget(shop);
      setLockShopReason('');
      return;
    }
    try {
      await api.updateAdminShopStatus(shop.slug, true);
      showToast?.(`Đã kích hoạt lại gian hàng '${shop.slug}'.`, 'success');
      await onDataChanged?.();
      await onShopsChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể kích hoạt gian hàng', 'error');
    }
  };

  const handleConfirmLockShop = async (e) => {
    e.preventDefault();
    if (!lockShopTarget) return;
    try {
      setSavingShopLock(true);
      await api.updateAdminShopStatus(lockShopTarget.slug, false, lockShopReason);
      showToast?.(
        `Đã tạm khóa gian hàng '${lockShopTarget.slug}' và thu hồi phiên các tài khoản chỉ thuộc shop này.`,
        'success'
      );
      setLockShopTarget(null);
      setLockShopReason('');
      await onDataChanged?.();
      await onShopsChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạm khóa gian hàng', 'error');
    } finally {
      setSavingShopLock(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <SectionHeader
          icon={PlusCircle}
          title="Khởi tạo Gian hàng (Tenant) mới"
          subtitle="Đăng ký không gian dữ liệu cô lập (slug ánh xạ 1-1 với scenario_tag) trên nền tảng"
        />
        <form onSubmit={handleCreateShop} className="space-y-3 text-xs sm:text-sm">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <input
              type="text"
              required
              value={shopName}
              onChange={(e) => setShopName(e.target.value)}
              placeholder="Tên hiển thị gian hàng (VD: Áo mưa Việt)"
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <input
              type="text"
              value={shopSlug}
              onChange={(e) => setShopSlug(e.target.value)}
              placeholder="Mã slug (tùy chọn, VD: shop_aomua_vn)"
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <select
              aria-label="Ngành hàng"
              value={industry}
              onChange={(e) => setIndustry(e.target.value)}
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              {(industries.length > 0 ? industries : INDUSTRY_FALLBACK_OPTIONS).map((ind) => (
                <option key={ind.industry} value={ind.industry}>
                  {ind.display_name || ind.industry}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center justify-between flex-wrap gap-3">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                Kênh áp dụng:
              </span>
              {ALL_CHANNELS.map((ch) => (
                <label
                  key={ch.code}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={shopPlatforms.includes(ch.code)}
                    onChange={() => togglePlatform(ch.code)}
                    className="rounded border-slate-300 text-indigo-600"
                  />
                  <span className="font-semibold">{ch.shortLabel}</span>
                </label>
              ))}
            </div>

            <Button type="submit" variant="primary" size="sm" disabled={creatingShop}>
              <PlusCircle className="w-3.5 h-3.5" />
              <span>{creatingShop ? 'Đang khởi tạo...' : 'Tạo gian hàng'}</span>
            </Button>
          </div>
        </form>
      </Card>

      <Card>
        <SectionHeader
          icon={Store}
          title={`Quản lý Gian hàng & Mức sử dụng (${filteredTenants.length}/${tenants.length})`}
          subtitle="Theo dõi thông số kỹ thuật, kết nối sàn, hạn mức AI tháng và tạm khóa/mở khóa gian hàng"
          actions={
            <div className="flex items-center gap-2 flex-wrap">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Tìm tên, slug, ngành..."
                  className="h-8 pl-8 pr-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                />
              </div>
              <select
                aria-label="Lọc trạng thái gian hàng"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              >
                <option value="">Tất cả trạng thái</option>
                <option value="active">Hoạt động</option>
                <option value="inactive">Tạm khóa</option>
              </select>
            </div>
          }
        />

        {loading && tenants.length === 0 ? (
          <LoadingState compact title="Đang tải danh sách gian hàng..." />
        ) : filteredTenants.length === 0 ? (
          <EmptyState
            icon={Store}
            title="Chưa có gian hàng phù hợp"
            description="Hãy tạo gian hàng mới ở biểu mẫu phía trên hoặc thử xóa bộ lọc."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm border-collapse">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-xs text-slate-500 uppercase">
                  <th className="py-2.5 px-3">Gian hàng</th>
                  <th className="py-2.5 px-3">Trạng thái</th>
                  <th className="py-2.5 px-3">Lưu trữ &amp; Nhân sự</th>
                  <th className="py-2.5 px-3">Kết nối sàn</th>
                  <th className="py-2.5 px-3">Tiêu thụ AI tháng</th>
                  <th className="py-2.5 px-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                {filteredTenants.map((shop) => {
                  const usage = shop.monthly_usage || {};
                  const connectors = shop.connectors || [];
                  return (
                    <tr key={shop.slug} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                      <td className="py-2.5 px-3">
                        <div className="font-semibold text-slate-900 dark:text-white flex items-center gap-2 flex-wrap">
                          <span>{shop.name}</span>
                          <Badge tone="neutral">{shop.slug}</Badge>
                        </div>
                        <div className="text-xs text-slate-500 mt-0.5">
                          Ngành: {shop.industry || 'raincoat'} • Sàn:{' '}
                          {(shop.platforms || []).map((p) => p.toUpperCase()).join(', ') || '—'}
                        </div>
                      </td>
                      <td className="py-2.5 px-3">
                        <Badge tone={shop.is_active ? 'success' : 'danger'}>
                          {shop.is_active ? 'Hoạt động' : 'Tạm khóa'}
                        </Badge>
                        {!shop.is_active && shop.locked_reason && (
                          <div
                            className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 max-w-[180px] truncate"
                            title={shop.locked_reason}
                          >
                            Lý do: {shop.locked_reason}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-xs text-slate-600 dark:text-slate-300 tabular-nums">
                        <div>
                          <strong>{(shop.review_count ?? 0).toLocaleString('vi-VN')}</strong> đánh giá
                        </div>
                        <div className="text-slate-500">
                          {shop.assigned_users_count ?? 0} nhân sự gán
                        </div>
                      </td>
                      <td className="py-2.5 px-3 text-xs">
                        {connectors.length === 0 ? (
                          <span className="text-slate-400">Chưa kết nối API</span>
                        ) : (
                          <div className="flex items-center gap-1.5 flex-wrap">
                            {connectors.map((c) => (
                              <Badge key={c.platform} tone="info">
                                <PlugZap className="w-3 h-3" />
                                <span>{String(c.platform).toUpperCase()}</span>
                              </Badge>
                            ))}
                          </div>
                        )}
                        {(shop.failed_reply_pushes ?? 0) > 0 && (
                          <div className="text-rose-600 text-[11px] mt-1 font-medium">
                            {shop.failed_reply_pushes} lỗi đẩy reply
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-xs text-slate-600 dark:text-slate-300 tabular-nums">
                        <div>
                          LLM: <strong>{usage.llm_reviews_used ?? 0}</strong>{' '}
                          <span className="text-slate-400">
                            (G:{usage.gemini_reviews_used ?? 0} / O:{usage.ollama_reviews_used ?? 0})
                          </span>
                        </div>
                        <div className="text-slate-500">
                          Rule: {usage.rule_reviews_used ?? 0} • Reply: {usage.replies_generated ?? 0}
                        </div>
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        <Button
                          variant={shop.is_active ? 'danger' : 'secondary'}
                          size="sm"
                          onClick={() => handleToggleShopStatus(shop)}
                        >
                          {shop.is_active ? (
                            <>
                              <Lock className="w-3.5 h-3.5" />
                              <span>Tạm khóa</span>
                            </>
                          ) : (
                            <>
                              <Unlock className="w-3.5 h-3.5" />
                              <span>Kích hoạt</span>
                            </>
                          )}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Lock Shop Modal with Reason */}
      <Modal
        isOpen={Boolean(lockShopTarget)}
        onClose={() => setLockShopTarget(null)}
        title={`Tạm khóa gian hàng: ${lockShopTarget?.name || lockShopTarget?.slug || ''}`}
        subtitle="Tài khoản Owner/CSKH chỉ gắn với gian hàng này sẽ lập tức bị khóa quyền đăng nhập và hiện Màn hình khóa"
        icon={Lock}
        maxWidth="max-w-md"
      >
        <form onSubmit={handleConfirmLockShop} className="space-y-3.5 text-sm">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Lý do tạm khóa (hiển thị trực tiếp cho Owner / CSKH)
            </label>
            <textarea
              rows={3}
              maxLength={300}
              value={lockShopReason}
              onChange={(e) => setLockShopReason(e.target.value)}
              placeholder="VD: Gian hàng đang tạm ngưng kiểm tra dữ liệu hoặc hết hạn sử dụng..."
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setLockShopTarget(null)}>
              Hủy
            </Button>
            <Button type="submit" variant="danger" size="sm" disabled={savingShopLock}>
              <Lock className="w-3.5 h-3.5" />
              <span>{savingShopLock ? 'Đang tạm khóa...' : 'Xác nhận tạm khóa'}</span>
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

// CreBy: MenBoyBMN
