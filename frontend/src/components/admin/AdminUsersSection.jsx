import React, { useMemo, useState } from 'react';
import { Users, UserPlus, Lock, Unlock, Pencil, KeyRound, Search } from 'lucide-react';
import { api } from '../../api/client';
import {
  Card,
  SectionHeader,
  Button,
  Badge,
  EmptyState,
  Modal,
  LoadingState,
  PasswordInput,
} from '../ui';

const ROLE_TONE = {
  admin: 'danger',
  owner: 'info',
  cskh: 'success',
};

export default function AdminUsersSection({
  users = [],
  tenants = [],
  currentUser = null,
  loading = false,
  onDataChanged,
  showToast,
}) {
  // Create user form
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [newRole, setNewRole] = useState('owner');
  const [selectedShops, setSelectedShops] = useState([]);
  const [creatingUser, setCreatingUser] = useState(false);

  // Filters
  const [roleFilter, setRoleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  // Edit user modal
  const [editingUser, setEditingUser] = useState(null);
  const [editFullName, setEditFullName] = useState('');
  const [editRole, setEditRole] = useState('owner');
  const [editShops, setEditShops] = useState([]);
  const [savingEdit, setSavingEdit] = useState(false);

  // Reset password modal
  const [resetTarget, setResetTarget] = useState(null);
  const [resetPassword, setResetPassword] = useState('');
  const [resetConfirm, setResetConfirm] = useState('');
  const [savingReset, setSavingReset] = useState(false);

  // Lock account modal with optional reason
  const [lockTarget, setLockTarget] = useState(null);
  const [lockReason, setLockReason] = useState('');
  const [savingLock, setSavingLock] = useState(false);

  const activeAdminCount = useMemo(
    () => users.filter((u) => String(u.role || '').toLowerCase() === 'admin' && u.is_active).length,
    [users]
  );

  const userEmailById = useMemo(() => {
    const map = {};
    users.forEach((u) => {
      map[u.id] = u.email;
    });
    return map;
  }, [users]);

  const ownerActiveMap = useMemo(() => {
    const map = {};
    users.forEach((u) => {
      map[u.id] = Boolean(u.is_active);
    });
    return map;
  }, [users]);

  const getAffectedCskhForOwner = (ownerUser) => {
    if (!ownerUser || String(ownerUser.role || '').toLowerCase() !== 'owner') return [];
    const ownerShops = new Set((ownerUser.allowed_shops || []).filter((s) => s && s !== '*'));
    if (ownerShops.size === 0) return [];
    const otherActiveOwners = users
      .filter(
        (u) =>
          u.id !== ownerUser.id &&
          String(u.role || '').toLowerCase() === 'owner' &&
          u.is_active
      )
      .map((u) => new Set(u.allowed_shops || []));
    return users.filter((u) => {
      if (u.id === ownerUser.id || String(u.role || '').toLowerCase() !== 'cskh' || !u.is_active) {
        return false;
      }
      const cShops = (u.allowed_shops || []).filter((s) => s && s !== '*');
      if (cShops.length === 0 || !cShops.every((s) => ownerShops.has(s))) return false;
      return !otherActiveOwners.some((oSet) => oSet.has('*') || cShops.every((s) => oSet.has(s)));
    });
  };

  const filteredUsers = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return users.filter((u) => {
      const r = String(u.role || 'owner').toLowerCase();
      if (roleFilter && r !== roleFilter) return false;
      if (statusFilter === 'active' && !u.is_active) return false;
      if (statusFilter === 'inactive' && u.is_active) return false;
      if (q) {
        const hay = `${u.email || ''} ${u.full_name || ''} ${(u.allowed_shops || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [users, roleFilter, statusFilter, searchQuery]);

  const toggleCreateShop = (slug) => {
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
    const cleanEmail = email.trim().toLowerCase();
    const cleanName = fullName.trim();
    if (!cleanEmail || !cleanName || password.length < 6) {
      showToast?.('Vui lòng nhập đủ email, họ tên và mật khẩu tối thiểu 6 ký tự.', 'error');
      return;
    }
    const targetShops = newRole === 'admin' ? ['*'] : selectedShops;
    if (newRole !== 'admin' && targetShops.length === 0) {
      showToast?.('Vui lòng chọn ít nhất 1 gian hàng cho tài khoản Owner/CSKH.', 'error');
      return;
    }
    try {
      setCreatingUser(true);
      await api.createAdminUser({
        email: cleanEmail,
        full_name: cleanName,
        password,
        role: newRole,
        allowed_shops: targetShops,
      });
      setEmail('');
      setFullName('');
      setPassword('');
      showToast?.(`Đã cấp/cập nhật tài khoản ${cleanEmail} (${newRole.toUpperCase()}).`, 'success');
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể lưu tài khoản người dùng', 'error');
    } finally {
      setCreatingUser(false);
    }
  };

  const openEditModal = (u) => {
    const r = String(u.role || 'owner').toLowerCase();
    setEditingUser(u);
    setEditFullName(u.full_name || '');
    setEditRole(r);
    setEditShops(r === 'admin' ? [] : [...(u.allowed_shops || []).filter((s) => s !== '*')]);
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (!editingUser) return;
    if (editRole !== 'admin' && editShops.length === 0) {
      showToast?.('Vui lòng chọn ít nhất 1 gian hàng cho Owner/CSKH.', 'error');
      return;
    }
    try {
      setSavingEdit(true);
      await api.updateAdminUser(editingUser.id, {
        full_name: editFullName.trim(),
        role: editRole,
        allowed_shops: editRole === 'admin' ? ['*'] : editShops,
      });
      showToast?.(`Đã cập nhật quyền & thông tin cho ${editingUser.email}.`, 'success');
      setEditingUser(null);
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể cập nhật tài khoản', 'error');
    } finally {
      setSavingEdit(false);
    }
  };

  const handleResetPasswordSubmit = async (e) => {
    e.preventDefault();
    if (!resetTarget) return;
    if (resetPassword.length < 8) {
      showToast?.('Mật khẩu mới phải có tối thiểu 8 ký tự.', 'error');
      return;
    }
    if (resetPassword !== resetConfirm) {
      showToast?.('Mật khẩu xác nhận không khớp.', 'error');
      return;
    }
    try {
      setSavingReset(true);
      await api.resetAdminUserPassword(resetTarget.id, resetPassword);
      showToast?.(
        `Đã đặt lại mật khẩu cho ${resetTarget.email} và thu hồi toàn bộ phiên cũ.`,
        'success'
      );
      setResetTarget(null);
      setResetPassword('');
      setResetConfirm('');
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể đặt lại mật khẩu', 'error');
    } finally {
      setSavingReset(false);
    }
  };

  const handleToggleUserStatus = async (user) => {
    if (user.is_active) {
      setLockTarget(user);
      setLockReason('');
      return;
    }
    try {
      const res = await api.updateAdminUserStatus(user.id, true);
      const restoredCount = Array.isArray(res?.restored_cskh) ? res.restored_cskh.length : 0;
      const suffix =
        restoredCount > 0
          ? ` (đã tự động mở khóa thêm ${restoredCount} tài khoản CSKH liên kết)`
          : '';
      showToast?.(`Đã mở khóa tài khoản ${user.email}${suffix}.`, 'success');
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể mở khóa tài khoản', 'error');
    }
  };

  const handleConfirmLockUser = async (e) => {
    e.preventDefault();
    if (!lockTarget) return;
    try {
      setSavingLock(true);
      const res = await api.updateAdminUserStatus(lockTarget.id, false, lockReason);
      const cascadedCount = Array.isArray(res?.cascaded_cskh) ? res.cascaded_cskh.length : 0;
      const suffix =
        cascadedCount > 0
          ? ` và khóa dây chuyền ${cascadedCount} tài khoản CSKH liên kết`
          : '';
      showToast?.(
        `Đã khóa tài khoản ${lockTarget.email}${suffix} (thu hồi toàn bộ phiên đăng nhập).`,
        'success'
      );
      setLockTarget(null);
      setLockReason('');
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể khóa tài khoản', 'error');
    } finally {
      setSavingLock(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <SectionHeader
          icon={UserPlus}
          title="Cấp tài khoản mới"
          subtitle="Tạo tài khoản Admin (hệ thống), Owner (chủ shop) hoặc CSKH và gán phạm vi gian hàng được phép truy cập"
        />
        <form onSubmit={handleCreateUser} className="space-y-3 text-xs sm:text-sm">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="Email đăng nhập..."
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <input
              type="text"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Họ và tên..."
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <PasswordInput
              required
              minLength={6}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Mật khẩu (>= 6 ký tự)"
              className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
            <select
              aria-label="Chọn vai trò"
              value={newRole}
              onChange={(e) => setNewRole(e.target.value)}
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 font-medium"
            >
              <option value="owner">OWNER — Chủ shop / Agency</option>
              <option value="cskh">CSKH — Nhân viên chăm sóc KH</option>
              <option value="admin">ADMIN — Quản trị hệ thống</option>
            </select>
          </div>

          {newRole === 'admin' ? (
            <div className="px-3 py-2 rounded-xl bg-rose-50/70 dark:bg-rose-950/30 border border-rose-200/80 dark:border-rose-800/60 text-xs text-rose-700 dark:text-rose-300">
              Vai trò <strong>ADMIN</strong> mặc định quản trị toàn nền tảng (<code>*</code>) và không thuộc dữ liệu bán hàng của shop riêng lẻ.
            </div>
          ) : (
            <div className="space-y-1.5">
              <div className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                Phân quyền gian hàng được phép truy cập:
              </div>
              {tenants.length === 0 ? (
                <div className="text-xs text-amber-600 dark:text-amber-400">
                  Chưa có gian hàng nào. Hãy khởi tạo gian hàng ở mục Gian hàng &amp; Hạn mức trước.
                </div>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {tenants.map((shop) => (
                    <label
                      key={shop.slug}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs cursor-pointer"
                    >
                      <input
                        type="checkbox"
                        checked={selectedShops.includes(shop.slug)}
                        onChange={() => toggleCreateShop(shop.slug)}
                        className="rounded border-slate-300 text-indigo-600"
                      />
                      <span className="font-medium">{shop.name}</span>
                      <span className="text-slate-400">({shop.slug})</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="flex justify-end">
            <Button type="submit" variant="primary" size="sm" disabled={creatingUser}>
              <UserPlus className="w-3.5 h-3.5" />
              <span>{creatingUser ? 'Đang lưu...' : 'Cấp tài khoản'}</span>
            </Button>
          </div>
        </form>
      </Card>

      <Card>
        <SectionHeader
          icon={Users}
          title={`Danh sách tài khoản (${filteredUsers.length}/${users.length})`}
          subtitle="Sửa quyền/gian hàng hoặc khóa tài khoản sẽ tự động thu hồi JWT và refresh token cũ"
          actions={
            <div className="flex items-center gap-2 flex-wrap">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Tìm email, tên, shop..."
                  className="h-8 pl-8 pr-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                />
              </div>
              <select
                aria-label="Lọc vai trò"
                value={roleFilter}
                onChange={(e) => setRoleFilter(e.target.value)}
                className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              >
                <option value="">Tất cả vai trò</option>
                <option value="admin">ADMIN</option>
                <option value="owner">OWNER</option>
                <option value="cskh">CSKH</option>
              </select>
              <select
                aria-label="Lọc trạng thái"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              >
                <option value="">Tất cả trạng thái</option>
                <option value="active">Hoạt động</option>
                <option value="inactive">Đã khóa</option>
              </select>
            </div>
          }
        />

        {loading && users.length === 0 ? (
          <LoadingState compact title="Đang tải danh sách tài khoản..." />
        ) : filteredUsers.length === 0 ? (
          <EmptyState
            icon={Users}
            title="Không tìm thấy tài khoản phù hợp"
            description="Thử xóa bộ lọc hoặc tạo tài khoản mới ở biểu mẫu phía trên."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm border-collapse">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-xs text-slate-500 uppercase">
                  <th className="py-2.5 px-3">Người dùng</th>
                  <th className="py-2.5 px-3">Vai trò</th>
                  <th className="py-2.5 px-3">Gian hàng được cấp</th>
                  <th className="py-2.5 px-3">Trạng thái</th>
                  <th className="py-2.5 px-3">Đăng nhập cuối</th>
                  <th className="py-2.5 px-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                {filteredUsers.map((u) => {
                  const roleStr = String(u.role || 'owner').toLowerCase();
                  const isSelf = currentUser?.user_id != null && u.id === currentUser.user_id;
                  const isLastActiveAdmin =
                    roleStr === 'admin' && u.is_active && activeAdminCount <= 1;
                  const isBlockedByOwner =
                    !u.is_active &&
                    u.locked_by_owner_id != null &&
                    ownerActiveMap[u.locked_by_owner_id] === false;
                  const lockDisabled =
                    (u.is_active && (isSelf || isLastActiveAdmin)) || isBlockedByOwner;

                  return (
                    <tr key={u.id} className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
                      <td className="py-2.5 px-3">
                        <div className="font-semibold text-slate-900 dark:text-white">
                          {u.full_name}
                          {isSelf && (
                            <span className="ml-1.5 text-[11px] font-normal text-indigo-600 dark:text-indigo-400">
                              (Bạn)
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-slate-500">{u.email}</div>
                      </td>
                      <td className="py-2.5 px-3">
                        <Badge tone={ROLE_TONE[roleStr] || 'neutral'}>
                          {roleStr.toUpperCase()}
                        </Badge>
                      </td>
                      <td className="py-2.5 px-3 text-xs text-slate-600 dark:text-slate-300">
                        {roleStr === 'admin'
                          ? 'Toàn hệ thống (*)'
                          : (u.allowed_shops || []).join(', ') || '—'}
                      </td>
                      <td className="py-2.5 px-3">
                        <Badge tone={u.is_active ? 'success' : 'danger'}>
                          {u.is_active
                            ? 'Hoạt động'
                            : u.locked_by_owner_id != null
                            ? 'Khóa theo Owner'
                            : 'Đã khóa'}
                        </Badge>
                        {!u.is_active && u.locked_by_owner_id != null && (
                          <div className="text-[11px] text-amber-600 dark:text-amber-400 mt-0.5">
                            Theo: {userEmailById[u.locked_by_owner_id] || `#${u.locked_by_owner_id}`}
                          </div>
                        )}
                        {!u.is_active && u.locked_reason && (
                          <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 max-w-[200px] truncate" title={u.locked_reason}>
                            Lý do: {u.locked_reason}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-xs text-slate-500 tabular-nums whitespace-nowrap">
                        {u.last_login_at
                          ? String(u.last_login_at).slice(0, 19).replace('T', ' ')
                          : 'Chưa từng'}
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="flex items-center justify-end gap-1.5 flex-wrap">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => openEditModal(u)}
                            title="Chỉnh sửa tên, vai trò và gian hàng"
                          >
                            <Pencil className="w-3.5 h-3.5" />
                            <span>Sửa</span>
                          </Button>
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => {
                              setResetTarget(u);
                              setResetPassword('');
                              setResetConfirm('');
                            }}
                            title="Đặt lại mật khẩu mới"
                          >
                            <KeyRound className="w-3.5 h-3.5" />
                            <span>Mật khẩu</span>
                          </Button>
                          <Button
                            variant={u.is_active ? 'danger' : 'secondary'}
                            size="sm"
                            disabled={lockDisabled}
                            onClick={() => handleToggleUserStatus(u)}
                            title={
                              isSelf && u.is_active
                                ? 'Không thể tự khóa tài khoản đang đăng nhập'
                                : isLastActiveAdmin
                                ? 'Không thể khóa Admin hoạt động cuối cùng'
                                : isBlockedByOwner
                                ? 'Cần mở khóa tài khoản Owner quản lý trước'
                                : u.is_active
                                ? 'Khóa tài khoản'
                                : 'Mở khóa tài khoản'
                            }
                          >
                            {u.is_active ? (
                              <>
                                <Lock className="w-3.5 h-3.5" />
                                <span>Khóa</span>
                              </>
                            ) : (
                              <>
                                <Unlock className="w-3.5 h-3.5" />
                                <span>Mở khóa</span>
                              </>
                            )}
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Edit User Modal */}
      <Modal
        isOpen={Boolean(editingUser)}
        onClose={() => setEditingUser(null)}
        title={`Chỉnh sửa tài khoản: ${editingUser?.email || ''}`}
        subtitle="Nếu hạ vai trò hoặc thu hẹp gian hàng, phiên đăng nhập hiện tại của người dùng sẽ bị thu hồi"
        icon={Pencil}
        maxWidth="max-w-lg"
      >
        <form onSubmit={handleSaveEdit} className="space-y-4 text-sm">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Họ và tên
            </label>
            <input
              type="text"
              required
              value={editFullName}
              onChange={(e) => setEditFullName(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Vai trò
            </label>
            <select
              value={editRole}
              onChange={(e) => setEditRole(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="owner">OWNER — Chủ shop / Agency</option>
              <option value="cskh">CSKH — Nhân viên chăm sóc KH</option>
              <option value="admin">ADMIN — Quản trị hệ thống</option>
            </select>
          </div>

          {editRole !== 'admin' && (
            <div className="space-y-1.5">
              <div className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                Gian hàng được phép truy cập
              </div>
              <div className="flex flex-wrap gap-2">
                {tenants.map((shop) => (
                  <label
                    key={shop.slug}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={editShops.includes(shop.slug)}
                      onChange={() => toggleEditShop(shop.slug)}
                      className="rounded border-slate-300 text-indigo-600"
                    />
                    <span className="font-medium">{shop.name}</span>
                    <span className="text-slate-400">({shop.slug})</span>
                  </label>
                ))}
              </div>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setEditingUser(null)}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" size="sm" disabled={savingEdit}>
              {savingEdit ? 'Đang lưu...' : 'Lưu thay đổi'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Reset Password Modal */}
      <Modal
        isOpen={Boolean(resetTarget)}
        onClose={() => setResetTarget(null)}
        title={`Đặt lại mật khẩu: ${resetTarget?.email || ''}`}
        subtitle="Mật khẩu mới sẽ có hiệu lực ngay lập tức và thu hồi toàn bộ phiên cũ"
        icon={KeyRound}
        maxWidth="max-w-md"
      >
        <form onSubmit={handleResetPasswordSubmit} className="space-y-3.5 text-sm">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Mật khẩu mới (tối thiểu 8 ký tự)
            </label>
            <PasswordInput
              required
              minLength={8}
              value={resetPassword}
              onChange={(e) => setResetPassword(e.target.value)}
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
              value={resetConfirm}
              onChange={(e) => setResetConfirm(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setResetTarget(null)}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" size="sm" disabled={savingReset}>
              {savingReset ? 'Đang cập nhật...' : 'Xác nhận đặt lại'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Lock User Modal with Reason & Cascade Preview */}
      <Modal
        isOpen={Boolean(lockTarget)}
        onClose={() => setLockTarget(null)}
        title={`Khóa tài khoản: ${lockTarget?.email || ''}`}
        subtitle="Tài khoản bị khóa sẽ lập tức bị thu hồi phiên và hiện Màn hình khóa khi sử dụng hoặc đăng nhập"
        icon={Lock}
        maxWidth="max-w-md"
      >
        <form onSubmit={handleConfirmLockUser} className="space-y-3.5 text-sm">
          {lockTarget && String(lockTarget.role || '').toLowerCase() === 'owner' && (() => {
            const affected = getAffectedCskhForOwner(lockTarget);
            return (
              <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800/70 text-xs text-amber-800 dark:text-amber-200 space-y-1">
                <div className="font-semibold">
                  Khóa dây chuyền Owner → CSKH ({affected.length} tài khoản CSKH sẽ bị khóa theo)
                </div>
                {affected.length > 0 ? (
                  <div className="text-[11px] opacity-90">
                    {affected.map((c) => c.email).join(', ')}
                  </div>
                ) : (
                  <div className="text-[11px] opacity-90">
                    Hiện không có tài khoản CSKH hoạt động nào phụ thuộc vào Owner này.
                  </div>
                )}
              </div>
            );
          })()}

          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Lý do khóa (hiển thị trực tiếp trên Màn hình khóa)
            </label>
            <textarea
              rows={3}
              maxLength={300}
              value={lockReason}
              onChange={(e) => setLockReason(e.target.value)}
              placeholder="VD: Tạm ngưng dịch vụ do chưa gia hạn gói hoặc vi phạm quy định vận hành..."
              className="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setLockTarget(null)}>
              Hủy
            </Button>
            <Button type="submit" variant="danger" size="sm" disabled={savingLock}>
              <Lock className="w-3.5 h-3.5" />
              <span>{savingLock ? 'Đang khóa...' : 'Xác nhận khóa'}</span>
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

// CreBy: MenBoyBMN
