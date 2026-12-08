import React from 'react';
import {
  ShieldCheck,
  Users,
  Store,
  AlertTriangle,
  Cpu,
  Database,
  Server,
  FileClock,
  RefreshCw,
  ArrowRight,
  CheckCircle2,
  ShieldAlert,
} from 'lucide-react';
import { Card, SectionHeader, Button, Badge, StatCard, LoadingState } from '../ui';

const WARNING_TONE = {
  critical: 'danger',
  warning: 'warning',
  info: 'info',
};

const WARNING_BOX = {
  critical:
    'border-rose-200 dark:border-rose-800/70 bg-rose-50/70 dark:bg-rose-950/30 text-rose-800 dark:text-rose-200',
  warning:
    'border-amber-200 dark:border-amber-800/70 bg-amber-50/70 dark:bg-amber-950/30 text-amber-800 dark:text-amber-200',
  info: 'border-indigo-200 dark:border-indigo-800/70 bg-indigo-50/60 dark:bg-indigo-950/30 text-indigo-800 dark:text-indigo-200',
};

export default function AdminOverviewSection({
  overview,
  loading = false,
  onRefresh,
  onNavigateSection,
  onOpenCapacityModal,
}) {
  const summary = overview?.summary || {};
  const usersSum = summary.users || { total: 0, active: 0, inactive: 0, by_role: {} };
  const shopsSum = summary.shops || { total: 0, active: 0, inactive: 0 };
  const jobsSum = summary.jobs || { total: 0, failed: 0, running: 0, failed_reply_pushes: 0 };
  const usageSum = summary.monthly_usage || {};
  const runtime = overview?.runtime || {};
  const aiEngine = overview?.ai_engine || {};
  const warnings = runtime.security_warnings || [];
  const dlqCount = summary.dlq_count ?? jobsSum.failed ?? 0;

  return (
    <div className="space-y-5">
      <Card>
        <SectionHeader
          icon={ShieldCheck}
          title="Tổng quan Vận hành Nền tảng (System Overview)"
          subtitle="Theo dõi sức khỏe hạ tầng, phân bổ người dùng/gian hàng, cảnh báo bảo mật và tình trạng tác vụ toàn hệ thống"
          actions={
            <div className="flex items-center gap-2 flex-wrap">
              {onOpenCapacityModal && (
                <Button variant="secondary" size="sm" onClick={onOpenCapacityModal}>
                  <Cpu className="w-3.5 h-3.5 text-emerald-500" />
                  <span>Năng lực AI &amp; Giới hạn</span>
                </Button>
              )}
              <Button variant="secondary" size="sm" disabled={loading} onClick={onRefresh}>
                <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
                <span>Làm mới</span>
              </Button>
            </div>
          }
        />

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            loading={loading && !overview}
            label="Tài khoản hệ thống"
            value={usersSum.total ?? 0}
            subtext={`${usersSum.active ?? 0} hoạt động • ${usersSum.inactive ?? 0} đã khóa`}
            footer={
              <span className="text-slate-500">
                Admin: <strong>{usersSum.by_role?.admin ?? 0}</strong> • Owner:{' '}
                <strong>{usersSum.by_role?.owner ?? 0}</strong> • CSKH:{' '}
                <strong>{usersSum.by_role?.cskh ?? 0}</strong>
              </span>
            }
            icon={Users}
            tone="indigo"
          />
          <StatCard
            loading={loading && !overview}
            label="Gian hàng (Tenants)"
            value={shopsSum.total ?? 0}
            subtext={`${shopsSum.active ?? 0} đang mở • ${shopsSum.inactive ?? 0} tạm khóa`}
            footer={
              <span className="text-slate-500">
                Tổng đánh giá lưu trữ:{' '}
                <strong>{(summary.total_reviews ?? 0).toLocaleString('vi-VN')}</strong>
              </span>
            }
            icon={Store}
            tone="emerald"
          />
          <StatCard
            loading={loading && !overview}
            label={`Lượt AI tháng ${overview?.month_key || ''}`.trim()}
            value={usageSum.llm_reviews_used ?? 0}
            subtext={`Gemini: ${usageSum.gemini_reviews_used ?? 0} • Ollama: ${usageSum.ollama_reviews_used ?? 0}`}
            footer={
              <span className="text-slate-500">
                Rule fallback: <strong>{usageSum.rule_reviews_used ?? 0}</strong> • Reply:{' '}
                <strong>{usageSum.replies_generated ?? 0}</strong>
              </span>
            }
            icon={Cpu}
            tone="indigo"
          />
          <StatCard
            loading={loading && !overview}
            label="Sự cố & Hàng đợi lỗi"
            value={dlqCount}
            subtext={`${jobsSum.running ?? 0} đang chạy • ${jobsSum.failed_reply_pushes ?? 0} lỗi đẩy sàn`}
            footer={
              <span className={dlqCount > 0 ? 'text-rose-600 font-semibold' : 'text-emerald-600'}>
                {dlqCount > 0 ? 'Cần kiểm tra Hàng đợi & Sự cố' : 'Hệ thống chạy ổn định'}
              </span>
            }
            icon={AlertTriangle}
            tone={dlqCount > 0 ? 'rose' : 'emerald'}
          />
        </div>
      </Card>

      {/* Core Infrastructure Status */}
      <Card>
        <SectionHeader
          icon={Server}
          title="Trạng thái Dịch vụ Lõi (Infrastructure & Runtime)"
          subtitle="Thông số kỹ thuật tầng lưu trữ, hàng đợi tác vụ nền và động cơ AI đang phục vụ toàn nền tảng"
        />
        {loading && !overview ? (
          <LoadingState compact title="Đang tải thông số hạ tầng..." />
        ) : (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="flex items-center justify-between">
              <span className="text-slate-500 flex items-center gap-1.5">
                <Database className="w-3.5 h-3.5 text-indigo-500" />
                Cơ sở dữ liệu
              </span>
              <Badge tone="success">Kết nối</Badge>
            </div>
            <div className="text-sm font-bold text-slate-900 dark:text-white uppercase">
              {runtime.database_backend || '—'}
            </div>
            <div className="text-slate-500">
              Môi trường: <strong>{runtime.environment || 'development'}</strong>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="flex items-center justify-between">
              <span className="text-slate-500 flex items-center gap-1.5">
                <Server className="w-3.5 h-3.5 text-emerald-500" />
                Hàng đợi nền (Queue)
              </span>
              <Badge tone={runtime.queue_backend === 'redis_rq' ? 'success' : 'info'}>
                {runtime.queue_backend || 'in_memory'}
              </Badge>
            </div>
            <div className="text-sm font-bold text-slate-900 dark:text-white">
              {runtime.queue_backend === 'redis_rq' ? 'Redis + RQ Worker' : 'In-Memory Background'}
            </div>
            <div className="text-slate-500">
              Tổng job ghi nhận: <strong>{jobsSum.total ?? 0}</strong>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="flex items-center justify-between">
              <span className="text-slate-500 flex items-center gap-1.5">
                <Cpu className="w-3.5 h-3.5 text-amber-500" />
                Động cơ AI chính
              </span>
              <Badge tone={aiEngine.engine_ready ? 'success' : 'warning'}>
                {aiEngine.engine_ready ? 'Sẵn sàng' : 'Fallback'}
              </Badge>
            </div>
            <div className="text-sm font-bold text-slate-900 dark:text-white truncate">
              {aiEngine.engine_label || '—'}
            </div>
            <div className="text-slate-500 truncate">
              Model: <strong>{aiEngine.active_model || 'b1_rule'}</strong>
            </div>
          </div>
        </div>
        )}
      </Card>

      {/* Security & Runtime Warnings */}
      <Card>
        <SectionHeader
          icon={ShieldAlert}
          title="Kiểm tra Cấu hình Bảo mật & Vận hành"
          subtitle="Phát hiện tự động các cờ cấu hình rủi ro trên môi trường triển khai hiện tại"
        />
        {loading && !overview ? (
          <LoadingState compact title="Đang kiểm tra bảo mật..." />
        ) : warnings.length === 0 ? (
          <div className="p-3.5 rounded-xl border border-emerald-200 dark:border-emerald-800/60 bg-emerald-50/70 dark:bg-emerald-950/25 flex items-center gap-2.5 text-xs text-emerald-800 dark:text-emerald-200">
            <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-600" />
            <span>Không phát hiện cảnh báo cấu hình bảo mật nào. Nền tảng đang đạt chuẩn Production.</span>
          </div>
        ) : (
          <div className="space-y-2">
            {warnings.map((w, idx) => (
              <div
                key={`${w.code || 'warn'}-${idx}`}
                className={`p-3 rounded-xl border text-xs flex items-center justify-between gap-3 flex-wrap ${
                  WARNING_BOX[w.severity] || WARNING_BOX.info
                }`}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <Badge tone={WARNING_TONE[w.severity] || 'info'}>
                    {String(w.severity || 'info').toUpperCase()}
                  </Badge>
                  <span className="font-medium">{w.message}</span>
                </div>
                <span className="font-mono text-[11px] opacity-75">{w.code}</span>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Quick Navigation Shortcuts */}
      {onNavigateSection && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {[
            {
              id: 'admin-users',
              title: 'Tài khoản & Phân quyền',
              desc: 'Cấp quyền, sửa shop & reset mật khẩu',
              icon: Users,
            },
            {
              id: 'admin-tenants',
              title: 'Gian hàng & Hạn mức',
              desc: 'Quản lý tenant, connector & quota tháng',
              icon: Store,
            },
            {
              id: 'admin-jobs',
              title: 'Hàng đợi & Sự cố',
              desc: `${dlqCount} job lỗi cần kiểm tra/xử lý`,
              icon: AlertTriangle,
            },
            {
              id: 'admin-audit',
              title: 'Nhật ký kiểm toán',
              desc: 'Truy vết thao tác & xuất CSV',
              icon: FileClock,
            },
          ].map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigateSection(item.id)}
                className="text-left p-4 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 hover:border-indigo-300 dark:hover:border-indigo-700 hover:shadow-sm transition flex items-start justify-between gap-3 group"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-white">
                    <Icon className="w-4 h-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
                    <span className="truncate">{item.title}</span>
                  </div>
                  <p className="text-xs text-slate-500 dark:text-slate-400">{item.desc}</p>
                </div>
                <ArrowRight className="w-4 h-4 text-slate-400 group-hover:text-indigo-600 shrink-0 mt-0.5" />
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
