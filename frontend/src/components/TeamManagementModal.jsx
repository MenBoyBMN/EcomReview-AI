import React, { useEffect, useState } from 'react';
import {
  Users,
  Store,
  UserPlus,
  Shield,
  Lock,
  Unlock,
  PlusCircle,
  Pencil,
  KeyRound,
  BarChart3,
  FileClock,
} from 'lucide-react';
import { api } from '../api/client';
import { ALL_SHOP_TYPES } from '../constants/taxonomy';
import { Modal, Button, Badge, LoadingState, BackendErrorState, PasswordInput } from './ui';

export default function TeamManagementModal({
  isOpen,
  onClose,
  pilotShops = [],
  activeScenarioTag = '',
  currentUser = null,
  onWorkspaceChanged,
  showToast,
}) {
  const isAdmin = currentUser?.role === 'admin';
  const [activeSection, setActiveSection] = useState('staff');
  const [users, setUsers] = useState([]);
  const [cskhStats, setCskhStats] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [auditShopFilter, setAuditShopFilter] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);

  // New staff / user form
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [newRole, setNewRole] = useState('cskh');
  const [allShopsAccess, setAllShopsAccess] = useState(false);
  const [selectedShops, setSelectedShops] = useState([]);
  const [creatingUser, setCreatingUser] = useState(false);

  // Inline edit CSKH user
  const [editingUserId, setEditingUserId] = useState(null);
  const [editFullName, setEditFullName] = useState('');
  const [editShops, setEditShops] = useState([]);
  const [savingEdit, setSavingEdit] = useState(false);

  // Inline reset password
  const [resetUserId, setResetUserId] = useState(null);
  const [resetPasswordVal, setResetPasswordVal] = useState('');
  const [savingReset, setSavingReset] = useState(false);

  // New Shop form
  const [shopName, setShopName] = useState('');
  const [shopType, setShopType] = useState('shopee');
  const [shopSlug, setShopSlug] = useState('');
  const [industry, setIndustry] = useState('raincoat');
  const [industries, setIndustries] = useState([]);
  const [creatingShop, setCreatingShop] = useState(false);

  const loadData = async (shopFilter = auditShopFilter) => {
    try {
      setLoading(true);
      setLoadError(null);
      const [uRes, indRes, perfRes, auditRes] = await Promise.all([
        api.getTeamUsers(),
        api.getIndustries().catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { industries: [] };
        }),
        api.getCskhPerformance('').catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { staff: [] };
        }),
        api.getAuditLogs(shopFilter, 60).catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { logs: [] };
        }),
      ]);
      setUsers(uRes?.users || []);
      setIndustries(indRes?.industries || []);
      setCskhStats(perfRes?.staff || []);
      setAuditLogs(auditRes?.logs || []);
    } catch (err) {
      const msg = err.message || 'Không tải được danh sách nhân sự';
      setLoadError(msg);
      showToast?.(msg, 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      loadData(auditShopFilter);
      if (pilotShops.length > 0) {
        const preferred =
          activeScenarioTag && pilotShops.some((s) => s.slug === activeScenarioTag)
            ? activeScenarioTag
            : pilotShops[0].slug;
        setSelectedShops((prev) => (prev.length > 0 ? prev : [preferred]));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, pilotShops, activeScenarioTag, auditShopFilter]);

  const toggleShop = (slug) => {
    setSelectedShops((prev) =>
      prev.includes(slug) ? prev.filter((s) => s !== slug) : [...prev, slug]
    );
  };

  const toggleEditShop = (slug) => {
    setEditShops((prev) =>
      prev.includes(slug) ? prev.filter((s) => s !== slug) : [...prev, slug]
    );
  };

  const handleCreateUser = async (e) => {
    e.preventDefault();
    const effectiveRole = isAdmin ? newRole : 'cskh';
    const effectiveShops =
      isAdmin && effectiveRole === 'admin' && allShopsAccess ? ['*'] : selectedShops;
    if (effectiveShops.length === 0) {
      showToast?.('Vui lòng chọn ít nhất 1 gian hàng cho tài khoản.', 'error');
      return;
    }
    try {
      setCreatingUser(true);
      await api.createTeamUser({
        email: email.trim(),
        full_name: fullName.trim() || email.trim(),
        password,
        role: effectiveRole,
        allowed_shops: effectiveShops,
      });
      setEmail('');
      setFullName('');
      setPassword('');
      setNewRole('cskh');
      setAllShopsAccess(false);
      showToast?.('Đã tạo tài khoản thành công!', 'success');
      await loadData();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo tài khoản mới', 'error');
    } finally {
      setCreatingUser(false);
    }
  };

  const handleSaveUserEdit = async (userId) => {
    if (editShops.length === 0) {
      showToast?.('Nhân viên CSKH phải được gán ít nhất 1 gian hàng.', 'error');
      return;
    }
    try {
      setSavingEdit(true);
      await api.updateTeamUser(userId, {
        full_name: editFullName.trim(),
        allowed_shops: editShops,
      });
      showToast?.('Đã cập nhật thông tin & phạm vi gian hàng cho nhân viên.', 'success');
      setEditingUserId(null);
      await loadData();
    } catch (err) {
      showToast?.(err.message || 'Không thể cập nhật nhân viên', 'error');
    } finally {
      setSavingEdit(false);
    }
  };

  const handleResetUserPassword = async (userId) => {
    if (resetPasswordVal.length < 8) {
      showToast?.('Mật khẩu mới phải có tối thiểu 8 ký tự.', 'error');
      return;
    }
    try {
      setSavingReset(true);
      await api.resetTeamUserPassword(userId, resetPasswordVal);
      showToast?.('Đã đặt lại mật khẩu và thu hồi toàn bộ phiên đăng nhập cũ.', 'success');
      setResetUserId(null);
      setResetPasswordVal('');
      await loadData();
    } catch (err) {
      showToast?.(err.message || 'Không thể đặt lại mật khẩu', 'error');
    } finally {
      setSavingReset(false);
    }
  };

  const handleToggleUserStatus = async (user) => {
    try {
      await api.updateTeamUserStatus(user.id, !user.is_active);
      showToast?.(
        !user.is_active
          ? `Đã mở khóa tài khoản ${user.email}`
          : `Đã khóa tài khoản ${user.email} (mọi phiên đăng nhập cũ bị thu hồi)`,
        'info'
      );
      await loadData();
    } catch (err) {
      showToast?.(err.message || 'Không thể cập nhật trạng thái nhân viên', 'error');
    }
  };

  const handleCreateShop = async (e) => {
    e.preventDefault();
    const derivedSlug =
      shopSlug.trim() ||
      shopName
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '_')
        .replace(/^_+|_+$/g, '');
    try {
      setCreatingShop(true);
      await api.createWorkspaceShop({
        name: shopName.trim(),
        slug: derivedSlug,
        industry,
        shop_type: shopType,
      });
      setShopName('');
      setShopSlug('');
      showToast?.('Đã thêm gian hàng mới vào hệ thống!', 'success');
      await onWorkspaceChanged?.();
      await loadData();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo gian hàng mới', 'error');
    } finally {
      setCreatingShop(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      icon={Users}
      title={isAdmin ? 'Quản trị Tài khoản & Gian hàng' : 'Quản lý Đội ngũ CSKH & Gian hàng'}
      subtitle={
        isAdmin
          ? 'Quản trị toàn bộ tài khoản (Admin / Owner / CSKH) và mở thêm gian hàng trong hệ thống'
          : 'Phân quyền nhân viên CSKH, theo dõi hiệu suất xử lý, xem nhật ký shop và mở thêm gian hàng'
      }
      maxWidth="max-w-3xl"
    >
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
          {[
            { id: 'staff', label: `Nhân sự CSKH (${users.length})`, icon: Users },
            { id: 'performance', label: `Hiệu suất CSKH (${cskhStats.length})`, icon: BarChart3 },
            { id: 'audit', label: `Nhật ký shop (${auditLogs.length})`, icon: FileClock },
            { id: 'shops', label: `Thêm gian hàng (${pilotShops.length})`, icon: Store },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = activeSection === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveSection(tab.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
                  active
                    ? 'bg-indigo-600 text-white'
                    : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>

        {activeSection === 'staff' && (
          <div className="space-y-4">
            <form
              onSubmit={handleCreateUser}
              className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-3"
            >
              <div className="text-xs font-bold text-slate-800 dark:text-slate-100 flex items-center gap-1.5">
                <UserPlus className="w-3.5 h-3.5 text-indigo-600" />
                <span>
                  {isAdmin ? 'Tạo tài khoản người dùng mới' : 'Tạo tài khoản nhân viên CSKH mới'}
                </span>
              </div>
              <div
                className={`grid grid-cols-1 ${isAdmin ? 'sm:grid-cols-4' : 'sm:grid-cols-3'} gap-2`}
              >
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="user@shop.vn"
                  className="h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                />
                <input
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Họ tên"
                  className="h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                />
                <PasswordInput
                  required
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Mật khẩu (>=6 ký tự)"
                  className="w-full h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                />
                {isAdmin && (
                  <select
                    aria-label="Vai trò tài khoản"
                    value={newRole}
                    onChange={(e) => {
                      const r = e.target.value;
                      setNewRole(r);
                      if (r !== 'admin') setAllShopsAccess(false);
                    }}
                    className="h-9 px-2.5 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                  >
                    <option value="cskh">CSKH</option>
                    <option value="owner">OWNER</option>
                    <option value="admin">ADMIN</option>
                  </select>
                )}
              </div>
              <div>
                <div className="text-[11px] font-semibold text-slate-600 dark:text-slate-400 mb-1">
                  Phân quyền gian hàng được phép truy cập:
                </div>
                <div className="flex flex-wrap gap-2">
                  {isAdmin && newRole === 'admin' && (
                    <label className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800 text-xs cursor-pointer">
                      <input
                        type="checkbox"
                        checked={allShopsAccess}
                        onChange={(e) => setAllShopsAccess(e.target.checked)}
                        className="rounded border-slate-300 text-indigo-600"
                      />
                      <span>Toàn hệ thống (*)</span>
                    </label>
                  )}
                  {!(isAdmin && newRole === 'admin' && allShopsAccess) &&
                    pilotShops.map((s) => (
                      <label
                        key={s.slug}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-xs cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={selectedShops.includes(s.slug)}
                          onChange={() => toggleShop(s.slug)}
                          className="rounded border-slate-300 text-indigo-600"
                        />
                        <span>{s.name}</span>
                      </label>
                    ))}
                </div>
              </div>
              <Button type="submit" variant="primary" size="sm" disabled={creatingUser}>
                <UserPlus className="w-3.5 h-3.5" />
                <span>
                  {creatingUser ? 'Đang tạo...' : isAdmin ? 'Cấp tài khoản' : 'Cấp tài khoản CSKH'}
                </span>
              </Button>
            </form>

            <div className="space-y-2 max-h-72 overflow-y-auto">
              {loading ? (
                <LoadingState compact title="Đang tải danh sách nhân sự..." />
              ) : loadError && users.length === 0 ? (
                <BackendErrorState message={loadError} onRetry={() => loadData(auditShopFilter)} />
              ) : (
                users.map((u) => {
                  const canManageStaff =
                    (isAdmin || String(u.role).toLowerCase() === 'cskh') &&
                    u.id !== currentUser?.user_id &&
                    u.id !== currentUser?.id;
                  const isEditingThis = editingUserId === u.id;
                  const isResettingThis = resetUserId === u.id;

                  return (
                    <div
                      key={u.id}
                      className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-3 flex-wrap">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-semibold text-xs text-slate-900 dark:text-white truncate">
                              {u.full_name}
                            </span>
                            <Badge
                              tone={
                                u.role === 'admin'
                                  ? 'danger'
                                  : u.role === 'owner'
                                  ? 'info'
                                  : 'neutral'
                              }
                            >
                              <Shield className="w-3 h-3 mr-1" />
                              {String(u.role).toUpperCase()}
                            </Badge>
                            <Badge tone={u.is_active ? 'success' : 'danger'}>
                              {u.is_active ? 'Hoạt động' : 'Đã khóa'}
                            </Badge>
                          </div>
                          <div className="text-[11px] text-slate-500 mt-0.5 truncate">
                            {u.email} • Shop: {(u.allowed_shops || []).join(', ') || '—'}
                          </div>
                        </div>

                        {canManageStaff && (
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => {
                                if (isEditingThis) {
                                  setEditingUserId(null);
                                } else {
                                  setResetUserId(null);
                                  setEditingUserId(u.id);
                                  setEditFullName(u.full_name || '');
                                  setEditShops([...(u.allowed_shops || [])]);
                                }
                              }}
                            >
                              <Pencil className="w-3.5 h-3.5" />
                              <span>Sửa shop</span>
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => {
                                if (isResettingThis) {
                                  setResetUserId(null);
                                } else {
                                  setEditingUserId(null);
                                  setResetUserId(u.id);
                                  setResetPasswordVal('');
                                }
                              }}
                            >
                              <KeyRound className="w-3.5 h-3.5" />
                              <span>Đặt lại MK</span>
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => handleToggleUserStatus(u)}
                            >
                              {u.is_active ? (
                                <>
                                  <Lock className="w-3.5 h-3.5 text-rose-500" />
                                  <span>Khóa</span>
                                </>
                              ) : (
                                <>
                                  <Unlock className="w-3.5 h-3.5 text-emerald-600" />
                                  <span>Mở khóa</span>
                                </>
                              )}
                            </Button>
                          </div>
                        )}
                      </div>

                      {isEditingThis && (
                        <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700 space-y-2.5 text-xs">
                          <div className="flex flex-wrap items-center gap-2">
                            <input
                              type="text"
                              value={editFullName}
                              onChange={(e) => setEditFullName(e.target.value)}
                              placeholder="Họ tên nhân viên"
                              className="h-8 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 flex-1 min-w-[180px]"
                            />
                          </div>
                          <div className="flex flex-wrap gap-2">
                            {pilotShops.map((s) => (
                              <label
                                key={s.slug}
                                className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 cursor-pointer"
                              >
                                <input
                                  type="checkbox"
                                  checked={editShops.includes(s.slug)}
                                  onChange={() => toggleEditShop(s.slug)}
                                  className="rounded border-slate-300 text-indigo-600"
                                />
                                <span>{s.name}</span>
                              </label>
                            ))}
                          </div>
                          <div className="flex justify-end gap-2">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => setEditingUserId(null)}
                            >
                              Hủy
                            </Button>
                            <Button
                              type="button"
                              variant="primary"
                              size="sm"
                              disabled={savingEdit}
                              onClick={() => handleSaveUserEdit(u.id)}
                            >
                              {savingEdit ? 'Đang lưu...' : 'Lưu phân quyền'}
                            </Button>
                          </div>
                        </div>
                      )}

                      {isResettingThis && (
                        <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700 flex items-center gap-2 flex-wrap text-xs">
                          <PasswordInput
                            wrapperClassName="flex-1 min-w-[200px]"
                            value={resetPasswordVal}
                            onChange={(e) => setResetPasswordVal(e.target.value)}
                            placeholder="Mật khẩu mới (>= 8 ký tự)"
                            className="w-full h-8 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                          />
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setResetUserId(null)}
                          >
                            Hủy
                          </Button>
                          <Button
                            type="button"
                            variant="primary"
                            size="sm"
                            disabled={savingReset}
                            onClick={() => handleResetUserPassword(u.id)}
                          >
                            {savingReset ? 'Đang lưu...' : 'Xác nhận MK mới'}
                          </Button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {activeSection === 'performance' && (
          <div className="space-y-3">
            <div className="text-xs text-slate-500 dark:text-slate-400">
              Thống kê sản lượng phản hồi, tỷ lệ đạt 6 quy tắc an toàn G1–G6 và số lỗi đẩy sàn theo từng nhân sự CSKH thuộc các gian hàng bạn quản lý.
            </div>
            {loading && cskhStats.length === 0 ? (
              <LoadingState compact title="Đang tải thống kê hiệu suất CSKH..." />
            ) : cskhStats.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-xl">
                Chưa có dữ liệu phản hồi CSKH nào được ghi nhận.
              </div>
            ) : (
              <div className="overflow-x-auto border border-slate-200 dark:border-slate-800 rounded-xl">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase">
                      <th className="py-2.5 px-3">Nhân sự</th>
                      <th className="py-2.5 px-3 text-right">Tổng nháp</th>
                      <th className="py-2.5 px-3 text-right">Đã gửi</th>
                      <th className="py-2.5 px-3 text-right">Chờ duyệt</th>
                      <th className="py-2.5 px-3 text-right">Đạt G1–G6</th>
                      <th className="py-2.5 px-3 text-right">Lỗi đẩy sàn</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {cskhStats.map((st) => (
                      <tr key={st.staff_email}>
                        <td className="py-2.5 px-3">
                          <div className="font-semibold text-slate-900 dark:text-white">
                            {st.full_name}
                          </div>
                          <div className="text-[11px] text-slate-500">{st.staff_email}</div>
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums font-medium">
                          {st.replies_total}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums font-semibold text-emerald-600">
                          {st.replies_sent}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums text-amber-600">
                          {st.pending_approval_count}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums">
                          <Badge tone={st.guardrail_pass_rate_pct >= 90 ? 'success' : 'warning'}>
                            {st.guardrail_pass_rate_pct}%
                          </Badge>
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums text-rose-600">
                          {st.push_failed_count}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {activeSection === 'audit' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Nhật ký thao tác CSKH, phê duyệt kế hoạch và thay đổi cấu hình trong gian hàng của bạn.
              </span>
              <select
                aria-label="Lọc nhật ký theo gian hàng"
                value={auditShopFilter}
                onChange={(e) => setAuditShopFilter(e.target.value)}
                className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              >
                <option value="">Tất cả gian hàng của tôi</option>
                {pilotShops.map((s) => (
                  <option key={s.slug} value={s.slug}>
                    {s.name} ({s.slug})
                  </option>
                ))}
              </select>
            </div>

            {loading && auditLogs.length === 0 ? (
              <LoadingState compact title="Đang tải nhật ký thao tác shop..." />
            ) : auditLogs.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-xl">
                Chưa có bản ghi nhật ký nào.
              </div>
            ) : (
              <div className="overflow-x-auto max-h-72 overflow-y-auto border border-slate-200 dark:border-slate-800 rounded-xl">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase">
                      <th className="py-2 px-3">Thời gian</th>
                      <th className="py-2 px-3">Người thực hiện</th>
                      <th className="py-2 px-3">Hành động</th>
                      <th className="py-2 px-3">Gian hàng</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {auditLogs.map((log) => (
                      <tr key={log.id}>
                        <td className="py-2 px-3 text-slate-500 tabular-nums whitespace-nowrap">
                          {String(log.created_at || '').slice(0, 19).replace('T', ' ')}
                        </td>
                        <td className="py-2 px-3">
                          <span className="font-semibold">{log.actor}</span>{' '}
                          <Badge tone="neutral">{String(log.actor_role || '').toUpperCase()}</Badge>
                        </td>
                        <td className="py-2 px-3 font-mono text-indigo-700 dark:text-indigo-300">
                          {log.action}
                        </td>
                        <td className="py-2 px-3">{log.scenario_tag || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {activeSection === 'shops' && (
          <form
            onSubmit={handleCreateShop}
            className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-3"
          >
            <div className="text-xs font-bold text-slate-800 dark:text-slate-100">
              Thêm gian hàng mới vào Workspace
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-400 mb-1">
                  Tên hiển thị gian hàng
                </label>
                <input
                  type="text"
                  required
                  value={shopName}
                  onChange={(e) => setShopName(e.target.value)}
                  placeholder="VD: Lumina Beauty Shopee Mall"
                  className="w-full h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-400 mb-1">
                  Mã Shop (Slug không dấu)
                </label>
                <input
                  type="text"
                  value={shopSlug}
                  onChange={(e) => setShopSlug(e.target.value)}
                  placeholder="vd: lumina_mall"
                  className="w-full h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-400 mb-1">
                  Loại gian hàng (1 kênh cố định)
                </label>
                <select
                  value={shopType}
                  onChange={(e) => setShopType(e.target.value)}
                  className="w-full h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                >
                  {ALL_SHOP_TYPES.map((st) => (
                    <option key={st.code} value={st.code}>
                      {st.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-400 mb-1">
                  Ngành hàng (Playbook AI)
                </label>
                <select
                  value={industry}
                  onChange={(e) => setIndustry(e.target.value)}
                  className="w-full h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                >
                {(industries.length > 0
                  ? industries
                  : [
                      { industry: 'raincoat', display_name: 'Áo mưa & Đồ đi mưa' },
                      { industry: 'fashion', display_name: 'Thời trang & May mặc' },
                      { industry: 'cosmetics', display_name: 'Mỹ phẩm & Chăm sóc da' },
                      { industry: 'home_living', display_name: 'Gia dụng & Đời sống' },
                      { industry: 'electronics', display_name: 'Phụ kiện & Điện tử' },
                      { industry: 'fnb', display_name: 'F&B — Nhà hàng, Quán ăn & Đồ uống' },
                      { industry: 'services', display_name: 'Dịch vụ — Spa, Phòng khám, Giáo dục' },
                      { industry: 'retail', display_name: 'Bán lẻ tổng hợp & Cửa hàng' },
                    ]
                ).map((item) => (
                  <option key={item.industry} value={item.industry}>
                    {item.display_name}
                  </option>
                ))}
              </select>
              </div>
            </div>
            <Button type="submit" variant="primary" size="sm" disabled={creatingShop}>
              <PlusCircle className="w-3.5 h-3.5" />
              <span>{creatingShop ? 'Đang tạo...' : 'Tạo gian hàng'}</span>
            </Button>
          </form>
        )}
      </div>
    </Modal>
  );
}

// CreBy: MenBoyBMN
