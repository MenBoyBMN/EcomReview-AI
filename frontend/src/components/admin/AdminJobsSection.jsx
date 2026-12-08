import React, { useMemo, useState } from 'react';
import { AlertTriangle, ShieldCheck, CheckCircle2, Clock } from 'lucide-react';
import { api } from '../../api/client';
import { Card, SectionHeader, Button, Badge, Segmented, EmptyState, LoadingState } from '../ui';

const JOB_STATUS_TONE = {
  completed: 'success',
  running: 'info',
  failed: 'danger',
  dismissed: 'neutral',
};

export default function AdminJobsSection({
  dlqEntries = [],
  jobs = [],
  tenants = [],
  loading = false,
  onDataChanged,
  showToast,
}) {
  const [statusFilter, setStatusFilter] = useState('');
  const [shopFilter, setShopFilter] = useState('');
  const [dismissingId, setDismissingId] = useState(null);

  const filteredJobs = useMemo(() => {
    return jobs.filter((j) => {
      if (statusFilter && String(j.status || '').toLowerCase() !== statusFilter) return false;
      if (shopFilter && j.scenario_tag !== shopFilter) return false;
      return true;
    });
  }, [jobs, statusFilter, shopFilter]);

  const handleDismissJob = async (jobId) => {
    if (!jobId) return;
    try {
      setDismissingId(jobId);
      await api.dismissAdminJob(jobId, 'Đã kiểm tra và xác nhận xử lý bởi Admin');
      showToast?.(`Đã đánh dấu xử lý tác vụ lỗi #${jobId}.`, 'success');
      await onDataChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể đánh dấu xử lý tác vụ', 'error');
    } finally {
      setDismissingId(null);
    }
  };

  const statusOptions = [
    { value: '', label: 'Tất cả', count: jobs.length },
    {
      value: 'failed',
      label: 'Thất bại',
      count: jobs.filter((j) => String(j.status).toLowerCase() === 'failed').length,
    },
    {
      value: 'running',
      label: 'Đang chạy',
      count: jobs.filter((j) => String(j.status).toLowerCase() === 'running').length,
    },
    {
      value: 'completed',
      label: 'Hoàn tất',
      count: jobs.filter((j) => String(j.status).toLowerCase() === 'completed').length,
    },
    {
      value: 'dismissed',
      label: 'Đã xử lý',
      count: jobs.filter((j) => String(j.status).toLowerCase() === 'dismissed').length,
    },
  ];

  return (
    <div className="space-y-4">
      <Card>
        <SectionHeader
          icon={AlertTriangle}
          title={`Hàng đợi Tác vụ Lỗi (DLQ / Failed Jobs: ${dlqEntries.length})`}
          subtitle="Các tiến trình chạy nền bị lỗi từ Redis DLQ và bảng system_jobs_audit cần Admin kiểm tra"
        />
        {loading && dlqEntries.length === 0 ? (
          <LoadingState compact title="Đang tải danh sách tác vụ lỗi..." />
        ) : dlqEntries.length === 0 ? (
          <EmptyState
            icon={ShieldCheck}
            title="Không có tác vụ lỗi nào"
            description="Tất cả tiến trình phân tích, đồng bộ sàn và đẩy phản hồi đều đang vận hành ổn định."
          />
        ) : (
          <div className="space-y-2.5">
            {dlqEntries.map((entry, idx) => (
              <div
                key={`${entry.job_id || 'dlq'}-${idx}`}
                className="p-3.5 rounded-xl border border-rose-200 dark:border-rose-800/60 bg-rose-50/50 dark:bg-rose-950/20 text-xs space-y-2"
              >
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Badge tone="danger">Job #{entry.job_id ?? 'N/A'}</Badge>
                    <span className="font-bold text-slate-900 dark:text-white">
                      {entry.job_type || 'unknown_job'}
                    </span>
                    {entry.scenario_tag && <Badge tone="neutral">{entry.scenario_tag}</Badge>}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500 tabular-nums">
                      {entry.source || 'jobs_audit'} •{' '}
                      {String(entry.failed_at || '').slice(0, 19).replace('T', ' ')}
                    </span>
                    {entry.job_id && (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={dismissingId === entry.job_id}
                        onClick={() => handleDismissJob(entry.job_id)}
                      >
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                        <span>
                          {dismissingId === entry.job_id ? 'Đang xử lý...' : 'Đánh dấu đã xử lý'}
                        </span>
                      </Button>
                    )}
                  </div>
                </div>
                <div className="text-rose-700 dark:text-rose-300 font-mono break-all">
                  {entry.error || 'Không có thông tin lỗi chi tiết'}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card>
        <SectionHeader
          icon={Clock}
          title={`Lịch sử Tiến trình Chạy nền (${filteredJobs.length})`}
          subtitle="Theo dõi toàn bộ các job ingest, phân tích AI, đồng bộ sàn và đẩy phản hồi"
          actions={
            <select
              aria-label="Lọc tiến trình theo gian hàng"
              value={shopFilter}
              onChange={(e) => setShopFilter(e.target.value)}
              className="h-8 px-2.5 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="">Tất cả gian hàng</option>
              {tenants.map((t) => (
                <option key={t.slug} value={t.slug}>
                  {t.name} ({t.slug})
                </option>
              ))}
            </select>
          }
        />

        <div className="mb-3">
          <Segmented options={statusOptions} value={statusFilter} onChange={setStatusFilter} />
        </div>

        {loading && jobs.length === 0 ? (
          <LoadingState compact title="Đang tải lịch sử tiến trình..." />
        ) : filteredJobs.length === 0 ? (
          <EmptyState
            icon={Clock}
            title="Chưa có lịch sử tiến trình phù hợp"
            description="Các job chạy nền sẽ được ghi nhận vào bảng system_jobs_audit."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase">
                  <th className="py-2 px-3">Job ID</th>
                  <th className="py-2 px-3">Loại tác vụ</th>
                  <th className="py-2 px-3">Gian hàng</th>
                  <th className="py-2 px-3">Trạng thái</th>
                  <th className="py-2 px-3">Tạo lúc</th>
                  <th className="py-2 px-3">Chi tiết</th>
                  <th className="py-2 px-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                {filteredJobs.map((job) => {
                  const st = String(job.status || '').toLowerCase();
                  return (
                    <tr key={job.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                      <td className="py-2 px-3 font-mono font-semibold">#{job.id}</td>
                      <td className="py-2 px-3 font-medium text-slate-800 dark:text-slate-100">
                        {job.job_type}
                      </td>
                      <td className="py-2 px-3">{job.scenario_tag || '—'}</td>
                      <td className="py-2 px-3">
                        <Badge tone={JOB_STATUS_TONE[st] || 'neutral'}>{st.toUpperCase()}</Badge>
                      </td>
                      <td className="py-2 px-3 text-slate-500 tabular-nums whitespace-nowrap">
                        {String(job.created_at || '').slice(0, 19).replace('T', ' ')}
                      </td>
                      <td className="py-2 px-3 text-slate-500 max-w-xs truncate font-mono">
                        {job.details && Object.keys(job.details).length > 0
                          ? JSON.stringify(job.details)
                          : '—'}
                      </td>
                      <td className="py-2 px-3 text-right">
                        {st === 'failed' && (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={dismissingId === job.id}
                            onClick={() => handleDismissJob(job.id)}
                          >
                            Đánh dấu xử lý
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

// CreBy: MenBoyBMN
