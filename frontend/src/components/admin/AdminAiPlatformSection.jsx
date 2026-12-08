import React from 'react';
import { Cpu, Gauge, Layers, Sparkles } from 'lucide-react';
import { Card, SectionHeader, Badge, EmptyState, LoadingState } from '../ui';

export default function AdminAiPlatformSection({ overview, industries = [], loading = false }) {
  if (loading && !overview) {
    return (
      <Card>
        <LoadingState title="Đang tải cấu hình động cơ AI & hạn mức..." />
      </Card>
    );
  }
  const ai = overview?.ai_engine || {};
  const quotas = overview?.engine_quotas || { gemini: 1000, ollama: 5000 };
  const limits = overview?.limits || {};
  const usage = overview?.summary?.monthly_usage || {};

  const geminiUsed = usage.gemini_reviews_used ?? 0;
  const geminiMax = quotas.gemini ?? 0;
  const geminiPct = geminiMax > 0 ? Math.min(100, Math.round((geminiUsed / geminiMax) * 100)) : 0;

  const ollamaUsed = usage.ollama_reviews_used ?? 0;
  const ollamaMax = quotas.ollama ?? 0;
  const ollamaPct = ollamaMax > 0 ? Math.min(100, Math.round((ollamaUsed / ollamaMax) * 100)) : 0;

  const limitItems = [
    { label: 'Dung lượng file tải lên tối đa', value: `${limits.max_upload_file_mb ?? '—'} MB` },
    { label: 'Số dòng tối đa / batch đồng bộ', value: limits.max_sync_upload_rows ?? '—' },
    { label: 'Số dòng tối đa / batch nền', value: limits.max_async_upload_rows ?? '—' },
    { label: 'Số luồng phân tích AI (Workers)', value: limits.analysis_workers ?? '—' },
    { label: 'Kích thước lô ghi CSDL (Batch)', value: limits.db_batch_size ?? '—' },
    { label: 'Giới hạn job / phút mỗi tenant', value: limits.max_jobs_per_minute ?? '—' },
    { label: 'Số gian hàng tối đa / workspace', value: limits.max_shops_per_workspace ?? '—' },
    { label: 'Số tài khoản tối đa / workspace', value: limits.max_users_per_workspace ?? '—' },
  ];

  return (
    <div className="space-y-4">
      <Card>
        <SectionHeader
          icon={Cpu}
          title="Cấu hình Động cơ AI & Cơ chế Dự phòng"
          subtitle="Trạng thái kết nối mô hình Cloud/Local, bộ nhớ đệm SHA-256 và chiến lược fallback sang B1 Rule"
        />
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="text-slate-500">Động cơ đang cấu hình</div>
            <div className="text-sm font-bold text-slate-900 dark:text-white">
              {ai.engine_label || '—'}
            </div>
            <div className="flex items-center gap-1.5 pt-1">
              <Badge tone={ai.engine_ready ? 'success' : 'warning'}>
                {ai.engine_ready ? 'Engine Ready' : 'Fallback Active'}
              </Badge>
              <Badge tone={ai.demo_cache_mode ? 'info' : 'neutral'}>
                Cache SHA-256: {ai.demo_cache_mode ? 'BẬT' : 'TẮT'}
              </Badge>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="text-slate-500">Model chính &amp; Pool dự phòng</div>
            <div className="text-sm font-bold text-slate-900 dark:text-white truncate">
              {ai.active_model || '—'}
            </div>
            <div className="text-slate-500 truncate">
              Pool: {(ai.model_pool || []).join(', ') || '—'}
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
            <div className="text-slate-500">Chiến lược an toàn (Fallback)</div>
            <div className="font-semibold text-slate-800 dark:text-slate-200">
              Bộ dự phòng: <code>{ai.fallback_analyzer || 'b1_rule'}</code>
            </div>
            <p className="text-slate-500 leading-relaxed">{ai.fallback_strategy || '—'}</p>
          </div>
        </div>
      </Card>

      <Card>
        <SectionHeader
          icon={Gauge}
          title={`Hạn mức Sử dụng AI Tháng ${overview?.month_key || ''}`.trim()}
          subtitle="Tổng lượt đánh giá đã gọi LLM toàn nền tảng so với hạn mức cấu hình theo Engine"
        />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-800 dark:text-slate-100">
                Google Gemini Cloud
              </span>
              <span className="tabular-nums font-bold">
                {geminiUsed} / {geminiMax === 0 ? 'Không giới hạn' : geminiMax}
              </span>
            </div>
            <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
              <div
                className="h-full bg-indigo-600 rounded-full transition-all"
                style={{ width: `${geminiPct}%` }}
              />
            </div>
          </div>

          <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-800 dark:text-slate-100">
                Ollama Local ({ai.ollama_model || 'qwen3:4b'})
              </span>
              <span className="tabular-nums font-bold">
                {ollamaUsed} / {ollamaMax === 0 ? 'Không giới hạn' : ollamaMax}
              </span>
            </div>
            <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
              <div
                className="h-full bg-emerald-600 rounded-full transition-all"
                style={{ width: `${ollamaPct}%` }}
              />
            </div>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          {limitItems.map((item) => (
            <div
              key={item.label}
              className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/80 dark:border-slate-800"
            >
              <div className="text-slate-500">{item.label}</div>
              <div className="text-sm font-bold text-slate-900 dark:text-white mt-0.5 tabular-nums">
                {item.value}
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card>
        <SectionHeader
          icon={Layers}
          title={`Mẫu Ngành hàng & Tri thức Playbook (${industries.length})`}
          subtitle="Các mẫu ngành hàng cấu hình sẵn bộ từ khóa, 8 khía cạnh ABSA và 12 mẫu hành động chuẩn"
        />
        {industries.length === 0 ? (
          <EmptyState
            icon={Sparkles}
            title="Chưa tải được danh sách ngành hàng"
            description="Kiểm tra kết nối tới /api/v1/industries trên Backend."
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            {industries.map((ind) => (
              <div
                key={ind.industry}
                className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-bold text-slate-900 dark:text-white">
                    {ind.display_name || ind.industry}
                  </span>
                  <Badge tone="info">{ind.industry}</Badge>
                </div>
                {ind.description && <p className="text-slate-500">{ind.description}</p>}
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}

// CreBy: MenBoyBMN
