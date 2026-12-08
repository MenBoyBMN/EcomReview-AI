import React from 'react';
import { FileClock, Download, Search, RefreshCw } from 'lucide-react';
import { Card, SectionHeader, Button, Badge, EmptyState, LoadingState } from '../ui';

const ROLE_TONE = {
  admin: 'danger',
  owner: 'info',
  cskh: 'success',
};

function escapeCsvCell(val) {
  let s = String(val ?? '');
  if (/^[=+\-@]/.test(s)) {
    s = `'${s}`;
  }
  return `"${s.replace(/"/g, '""')}"`;
}

export default function AdminAuditSection({
  auditLogs = [],
  tenants = [],
  shopFilter = '',
  roleFilter = '',
  searchQuery = '',
  onShopFilterChange,
  onRoleFilterChange,
  onSearchQueryChange,
  onRefresh,
  loading = false,
}) {
  const handleExportCsv = () => {
    const headers = [
      'id',
      'created_at',
      'actor',
      'actor_role',
      'action',
      'scenario_tag',
      'target_type',
      'target_id',
      'ip_address',
      'details',
    ];
    const rows = auditLogs.map((log) =>
      [
        log.id,
        log.created_at,
        log.actor,
        log.actor_role,
        log.action,
        log.scenario_tag || '',
        log.target_type || '',
        log.target_id || '',
        log.ip_address || '',
        log.details && Object.keys(log.details).length > 0 ? JSON.stringify(log.details) : '',
      ]
        .map(escapeCsvCell)
        .join(',')
    );
    const csvContent = `\uFEFF${[headers.join(','), ...rows].join('\r\n')}`;
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `EcomReview_AuditLogs_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <Card>
      <SectionHeader
        icon={FileClock}
        title={`Nhật ký Kiểm toán Toàn hệ thống (${auditLogs.length})`}
        subtitle="Ghi nhận bất biến các thao tác nhạy cảm: phân quyền, reset mật khẩu, khóa gian hàng, kết nối sàn và xuất dữ liệu"
        actions={
          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => onSearchQueryChange?.(e.target.value)}
                placeholder="Tìm actor, action, target..."
                className="h-8 pl-8 pr-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              />
            </div>

            <select
              aria-label="Lọc nhật ký theo vai trò"
              value={roleFilter}
              onChange={(e) => onRoleFilterChange?.(e.target.value)}
              className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="">Tất cả vai trò</option>
              <option value="admin">ADMIN</option>
              <option value="owner">OWNER</option>
              <option value="cskh">CSKH</option>
            </select>

            <select
              aria-label="Lọc nhật ký theo gian hàng"
              value={shopFilter}
              onChange={(e) => onShopFilterChange?.(e.target.value)}
              className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="">Tất cả gian hàng</option>
              {tenants.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name} ({s.slug})
                </option>
              ))}
            </select>

            <Button variant="secondary" size="sm" disabled={loading} onClick={onRefresh}>
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span>Lọc</span>
            </Button>

            <Button
              variant="secondary"
              size="sm"
              disabled={auditLogs.length === 0}
              onClick={handleExportCsv}
            >
              <Download className="w-3.5 h-3.5 text-emerald-600" />
              <span>Xuất CSV</span>
            </Button>
          </div>
        }
      />

      {loading && auditLogs.length === 0 ? (
        <LoadingState compact title="Đang tải nhật ký kiểm toán..." />
      ) : auditLogs.length === 0 ? (
        <EmptyState
          icon={FileClock}
          title="Chưa có bản ghi kiểm toán phù hợp"
          description="Các thao tác quản trị, bảo mật và CSKH nhạy cảm sẽ tự động được ghi lại tại đây."
        />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase">
                <th className="py-2 px-3">Thời gian</th>
                <th className="py-2 px-3">Người thực hiện</th>
                <th className="py-2 px-3">Hành động</th>
                <th className="py-2 px-3">Gian hàng</th>
                <th className="py-2 px-3">IP / Đối tượng</th>
                <th className="py-2 px-3">Chi tiết</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
              {auditLogs.map((log) => (
                <tr key={log.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                  <td className="py-2 px-3 text-slate-500 tabular-nums whitespace-nowrap">
                    {String(log.created_at || '').slice(0, 19).replace('T', ' ')}
                  </td>
                  <td className="py-2 px-3 whitespace-nowrap">
                    <span className="font-semibold text-slate-800 dark:text-slate-100">
                      {log.actor}
                    </span>{' '}
                    <Badge tone={ROLE_TONE[String(log.actor_role || '').toLowerCase()] || 'neutral'}>
                      {String(log.actor_role || '').toUpperCase()}
                    </Badge>
                  </td>
                  <td className="py-2 px-3 font-mono text-indigo-700 dark:text-indigo-300">
                    {log.action}
                  </td>
                  <td className="py-2 px-3">{log.scenario_tag || '—'}</td>
                  <td className="py-2 px-3 text-slate-500 whitespace-nowrap">
                    {log.ip_address || '—'}
                    {log.target_id ? ` • ${log.target_type || ''}:${log.target_id}` : ''}
                  </td>
                  <td className="py-2 px-3 text-slate-500 max-w-xs truncate font-mono">
                    {log.details && Object.keys(log.details).length > 0
                      ? JSON.stringify(log.details)
                      : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// CreBy: MenBoyBMN
