import React, { useCallback, useEffect, useState } from 'react';
import { Cpu, Server, Activity, CheckCircle2, AlertTriangle, ShieldCheck } from 'lucide-react';
import { api } from '../api/client';
import { Modal, Badge, Button, LoadingState, BackendErrorState } from './ui';

export default function SystemCapacityModal({ isOpen, onClose, scenarioTag, showToast }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);

  const loadCapacity = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    api
      .getSystemCapacity('', '')
      .then((res) => setData(res))
      .catch((err) => {
        const msg = err.message || 'Không tải được thông tin năng lực hệ thống';
        setLoadError(msg);
        showToast?.(msg, 'error');
      })
      .finally(() => setLoading(false));
  }, [showToast]);

  useEffect(() => {
    if (!isOpen) return;
    loadCapacity();
  }, [isOpen, scenarioTag, loadCapacity]);

  const ai = data?.ai_engine || {};
  const engines = Array.isArray(data?.ai_engines) ? data.ai_engines : [];
  const systemScope = data?.quota_scope === 'system';
  const limits = data?.limits || {};
  const usage = data?.usage || {};
  const modelPool = Array.isArray(ai.model_pool) ? ai.model_pool : [];

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      icon={Cpu}
      title="Năng lực & Giới hạn hệ thống"
      subtitle="Cấu hình mô hình AI, giới hạn kỹ thuật của máy chủ local và thống kê vận hành trong không gian làm việc"
      maxWidth="max-w-2xl"
    >
      {loading ? (
        <LoadingState
          compact
          title="Đang kiểm tra năng lực hệ thống và mô hình AI..."
        />
      ) : loadError && !data ? (
        <BackendErrorState message={loadError} onRetry={loadCapacity} />
      ) : (
        <div className="space-y-4 text-sm">
          {/* 1a. Per-engine models & monthly quota (Gemini cloud + Ollama local) */}
          {engines.length > 0 && (
            <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Cpu className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
                  <span className="font-bold text-slate-900 dark:text-white text-xs sm:text-sm">
                    Mô hình AI & hạn mức tháng {data?.month_key || 'hiện tại'}
                  </span>
                </div>
                <span className="text-[11px] text-slate-500">
                  {systemScope
                    ? 'Admin: số liệu tổng toàn hệ thống (hạn mức áp dụng riêng cho từng workspace)'
                    : 'Hạn mức tính chung cho các gian hàng trong workspace của bạn'}
                </span>
              </div>

              {engines.map((e) => {
                const unlimited = e.monthly_quota == null;
                const pct = e.percent_used ?? 0;
                const barTone = e.exhausted
                  ? 'bg-rose-500'
                  : pct >= 80
                  ? 'bg-amber-500'
                  : 'bg-indigo-500';
                return (
                  <div
                    key={e.key}
                    className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="font-semibold text-slate-900 dark:text-white text-xs sm:text-sm">
                        {e.label}
                        {e.is_primary ? (
                          <span className="ml-1.5 text-[10px] font-medium text-indigo-600 dark:text-indigo-400">
                            (động cơ chính)
                          </span>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Badge tone={e.ready ? 'success' : 'warning'}>
                          {e.ready ? 'Sẵn sàng' : e.status_note}
                        </Badge>
                        {e.exhausted && <Badge tone="danger">Hết hạn mức - đã ngưng</Badge>}
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                      <div>
                        <div className="text-[11px] text-slate-500">
                          {e.kind === 'local' ? 'Model local' : 'Model chính'}
                        </div>
                        <div className="font-semibold text-slate-900 dark:text-white truncate">
                          {e.model}
                        </div>
                      </div>
                      <div>
                        <div className="text-[11px] text-slate-500">
                          {e.kind === 'local' ? 'Model đã cài trên máy' : 'Model dự phòng (Pool)'}
                        </div>
                        <div
                          className="font-semibold text-slate-900 dark:text-white truncate"
                          title={(e.model_pool || []).join(', ')}
                        >
                          {(e.model_pool || []).length > 0 ? e.model_pool.join(', ') : 'Chưa có'}
                        </div>
                      </div>
                    </div>

                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-slate-600 dark:text-slate-300">
                        <span>
                          Đã dùng:{' '}
                          <b className="tabular-nums">{(e.used || 0).toLocaleString('vi-VN')}</b>
                          {unlimited
                            ? ' đánh giá (không giới hạn)'
                            : ` / ${e.monthly_quota.toLocaleString('vi-VN')} đánh giá`}
                        </span>
                        {!unlimited && e.remaining != null && (
                          <span className="tabular-nums">
                            Còn lại: {e.remaining.toLocaleString('vi-VN')}
                          </span>
                        )}
                      </div>
                      {!unlimited && e.percent_used != null && (
                        <div className="w-full h-1.5 rounded-full bg-slate-200 dark:bg-slate-700 overflow-hidden">
                          <div
                            className={`h-full ${barTone} transition-all`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}

              <div className="p-2.5 rounded-xl bg-indigo-50/70 dark:bg-indigo-950/30 border border-indigo-100 dark:border-indigo-900/60 flex items-start gap-2 text-xs text-slate-700 dark:text-slate-300">
                <ShieldCheck className="w-4 h-4 text-indigo-600 dark:text-indigo-400 shrink-0 mt-0.5" />
                <span>
                  Khi một model hết hạn mức, tác vụ chọn thẳng model đó sẽ bị chặn; chế độ Tự động sẽ
                  bỏ qua model đó và dùng model còn lại hoặc Bộ từ điển tiếng Việt (không giới hạn).
                </span>
              </div>
            </div>
          )}

          {/* 1b. Primary AI engine summary (legacy view when per-engine data is unavailable) */}
          {engines.length === 0 && (
          <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
                <span className="font-bold text-slate-900 dark:text-white text-xs sm:text-sm">
                  Động cơ AI: {ai.engine_label || 'Google Gemini Cloud'}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <Badge tone={ai.engine_ready ? 'success' : 'warning'}>
                  {ai.engine_ready ? (
                    <span className="inline-flex items-center gap-1">
                      <CheckCircle2 className="w-3 h-3" />
                      Sẵn sàng
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1">
                      <AlertTriangle className="w-3 h-3" />
                      Đang dùng B1 Fallback
                    </span>
                  )}
                </Badge>
                <Badge tone={ai.demo_cache_mode ? 'info' : 'neutral'}>
                  {ai.demo_cache_mode ? 'Cache SHA-256: Bật' : 'Cache: Tắt'}
                </Badge>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Model chính</div>
                <div className="font-semibold text-slate-900 dark:text-white truncate">
                  {ai.active_model || 'gemini-4-hydrogen'}
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Model dự phòng (Pool)</div>
                <div className="font-semibold text-slate-900 dark:text-white truncate">
                  {modelPool.length > 0 ? modelPool.join(', ') : 'b1_rule'}
                </div>
              </div>
            </div>

            {ai.fallback_strategy && (
              <div className="p-2.5 rounded-xl bg-indigo-50/70 dark:bg-indigo-950/30 border border-indigo-100 dark:border-indigo-900/60 flex items-start gap-2 text-xs text-slate-700 dark:text-slate-300">
                <ShieldCheck className="w-4 h-4 text-indigo-600 dark:text-indigo-400 shrink-0 mt-0.5" />
                <span>{ai.fallback_strategy}</span>
              </div>
            )}
          </div>
          )}

          {/* 2. Technical System & Resource Limits */}
          <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Server className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
                <span className="font-bold text-slate-900 dark:text-white text-xs sm:text-sm">
                  Giới hạn kỹ thuật cho mỗi không gian làm việc
                </span>
              </div>
              <span className="text-[11px] text-slate-500">
                DB: {limits.database_backend || 'sqlite'} • Queue: {limits.queue_backend || 'in_memory'}
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Kích thước tệp tối đa</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {limits.max_upload_file_mb ?? 5} MB
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Batch đồng bộ / chạy nền</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {(limits.max_sync_upload_rows ?? 1000).toLocaleString('vi-VN')} /{' '}
                  {(limits.max_async_upload_rows ?? 5000).toLocaleString('vi-VN')} dòng
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Độ dài review tối đa</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {(limits.max_review_chars ?? 1500).toLocaleString('vi-VN')} ký tự
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Luồng phân tích song song</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {limits.analysis_workers ?? 6} workers
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Tốc độ tác vụ tối đa</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {limits.max_jobs_per_minute ?? 15} jobs / phút
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Giới hạn shop / nhân sự</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {limits.max_shops_per_workspace ?? 50} shop • {limits.max_users_per_workspace ?? 50} user
                </div>
              </div>
            </div>
          </div>

          {/* 3. Factual Workspace Usage */}
          <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity className="w-4 h-4 text-sky-600 dark:text-sky-400" />
                <span className="font-bold text-slate-900 dark:text-white text-xs sm:text-sm">
                  Thống kê vận hành tháng {data?.month_key || 'hiện tại'}
                </span>
              </div>
              <span className="text-[11px] text-slate-500">
                Tổng review trong không gian: {(usage.workspace_reviews_total || 0).toLocaleString('vi-VN')}
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center text-xs">
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Review AI (LLM)</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {(usage.llm_reviews_used || 0).toLocaleString('vi-VN')}
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Review B1 Rule</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {(usage.rule_reviews_used || 0).toLocaleString('vi-VN')}
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Nháp phản hồi CSKH</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {(usage.replies_generated || 0).toLocaleString('vi-VN')}
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700">
                <div className="text-[11px] text-slate-500">Gian hàng / Nhân sự</div>
                <div className="font-bold text-slate-900 dark:text-white tabular-nums">
                  {usage.shops_used || 0} / {usage.users_used || 0}
                </div>
              </div>
            </div>
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-slate-100 dark:border-slate-800">
            <span className="text-[11px] text-slate-500">
              Giới hạn được điều chỉnh qua biến môi trường (.env) phù hợp với cấu hình máy chạy local/lab.
            </span>
            <Button type="button" variant="secondary" size="sm" onClick={onClose}>
              Đóng
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

// CreBy: MenBoyBMN
