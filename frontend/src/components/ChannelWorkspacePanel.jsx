import React, { useCallback, useEffect, useState } from 'react';
import {
  Globe,
  AlertTriangle,
  Star,
  Clock,
  Sparkles,
  ArrowRight,
  RefreshCw,
} from 'lucide-react';
import { api } from '../api/client';
import { getShopTypeMeta } from '../constants/taxonomy';
import { Card, Badge, Button, SectionHeader } from './ui';
import ShopTypeIcon from './ShopTypeIcon';
import WebsiteBridgePanel from './WebsiteBridgePanel';
import OfflineBranchesPanel from './OfflineBranchesPanel';

export default function ChannelWorkspacePanel({
  scenarioTag,
  shopInfo,
  onNavigateTab,
  showToast,
}) {
  const shopType = String(
    shopInfo?.shop_type || shopInfo?.platforms?.[0] || 'shopee'
  ).toLowerCase();
  const meta = getShopTypeMeta(shopType);
  const [analytics, setAnalytics] = useState(null);
  const [loading, setLoading] = useState(true);

  const loadChannelStats = useCallback(async () => {
    if (!scenarioTag) return;
    try {
      setLoading(true);
      const res = await api.getChannelAnalytics(scenarioTag);
      setAnalytics(res);
    } catch {
      setAnalytics(null);
    } finally {
      setLoading(false);
    }
  }, [scenarioTag]);

  useEffect(() => {
    loadChannelStats();
  }, [loadChannelStats]);

  if (loading && !analytics && shopType !== 'website' && shopType !== 'offline_store') {
    return (
      <Card>
        <div className="py-5 text-center text-xs text-slate-400">
          Đang tải chỉ số chuyên biệt cho kênh {meta.label}...
        </div>
      </Card>
    );
  }

  if (shopType === 'website') {
    const prodHealth = analytics?.product_health || [];
    return (
      <div className="space-y-4">
        <WebsiteBridgePanel scenarioTag={scenarioTag} showToast={showToast} />
        {prodHealth.length > 0 && (
          <Card>
            <SectionHeader
              icon={Globe}
              title="Sức khỏe sản phẩm trên Website"
              subtitle="Tổng hợp tỷ lệ đánh giá tiêu cực theo từng mã sản phẩm gửi về từ Website."
            />
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {prodHealth.slice(0, 6).map((p) => (
                <div
                  key={p.product}
                  className="p-3 rounded-xl border border-slate-100 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40"
                >
                  <div className="text-xs font-bold text-slate-900 dark:text-white truncate">
                    {p.product}
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-slate-500 mt-1.5">
                    <span>{p.total} đánh giá</span>
                    <span>{p.avg_rating ? `${p.avg_rating}★` : '—'}</span>
                    <span className={p.neg_count > 0 ? 'text-rose-600 font-semibold' : ''}>
                      {p.neg_count} tiêu cực
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        )}
      </div>
    );
  }

  if (shopType === 'offline_store') {
    return (
      <OfflineBranchesPanel
        scenarioTag={scenarioTag}
        branchComparison={analytics?.branch_comparison || []}
        onChanged={loadChannelStats}
        showToast={showToast}
      />
    );
  }

  if (shopType === 'facebook') {
    const intents = analytics?.intent_breakdown || {};
    const posts = analytics?.post_insights || [];
    const ms = analytics?.messenger_summary || {};
    return (
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5">
            <ShopTypeIcon shopType="facebook" size="md" />
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Không gian Fanpage Facebook — Tách Lead / Khiếu nại & Messenger
              </h3>
              <p className="text-xs text-slate-500">
                Theo dõi hiệu quả từng bài viết, phân loại khách hỏi mua vs khiếu nại và hộp thư Messenger 2 chiều.
              </p>
            </div>
          </div>
          <Button size="sm" variant="primary" onClick={() => onNavigateTab?.('reviews')}>
            <span>Mở CSKH & Messenger</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          {[
            { label: 'Khách hỏi mua (Lead)', val: intents.lead || 0, tone: 'info' },
            { label: 'Khiếu nại sau bán', val: intents.complaint || 0, tone: 'danger' },
            { label: 'Đánh giá Fanpage', val: intents.review || 0, tone: 'success' },
            { label: 'Bình luận Spam', val: intents.spam || 0, tone: 'neutral' },
            {
              label: `Messenger (${ms.unread_messages || 0} chưa đọc)`,
              val: ms.total_threads || 0,
              tone: 'purple',
            },
          ].map((k) => (
            <div
              key={k.label}
              className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800"
            >
              <div className="text-[11px] text-slate-500">{k.label}</div>
              <div className="text-lg font-bold text-slate-900 dark:text-white mt-0.5 tabular-nums">
                {k.val}
              </div>
            </div>
          ))}
        </div>

        {posts.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-slate-500">
                  <th className="py-2 pr-3 font-semibold">Bài viết / Nguồn</th>
                  <th className="py-2 px-3 font-semibold text-right">Tổng tương tác</th>
                  <th className="py-2 px-3 font-semibold text-right">Hỏi mua (Lead)</th>
                  <th className="py-2 pl-3 font-semibold text-right">Khiếu nại</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {posts.slice(0, 6).map((p) => (
                  <tr key={p.source_post_id}>
                    <td className="py-2 pr-3">
                      <div className="font-semibold text-slate-800 dark:text-slate-200 truncate max-w-xs">
                        {p.post_title || p.source_post_id}
                      </div>
                      <div className="text-[10px] font-mono text-slate-400">{p.source_post_id}</div>
                    </td>
                    <td className="py-2 px-3 text-right tabular-nums">{p.total_interactions}</td>
                    <td className="py-2 px-3 text-right tabular-nums text-indigo-600 font-semibold">
                      {p.lead_count}
                    </td>
                    <td className="py-2 pl-3 text-right tabular-nums text-rose-600 font-semibold">
                      {p.complaint_count}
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

  if (shopType === 'tiktok') {
    const nrr = analytics?.negative_review_rate ?? 0;
    const mismatch = analytics?.live_video_mismatch_signals || { count: 0, samples: [] };
    const sla = analytics?.sla_summary || {};
    return (
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5">
            <ShopTypeIcon shopType="tiktok" size="md" />
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Giám sát TikTok Shop — NRR & Cảnh báo sai mẫu Live/Video
              </h3>
              <p className="text-xs text-slate-500">
                Chỉ số Negative Review Rate (1–2★) ảnh hưởng trực tiếp điểm Shop Performance Score (SPS) trên TikTok.
              </p>
            </div>
          </div>
          <Button size="sm" variant="ghost" onClick={loadChannelStats}>
            <RefreshCw className="w-3.5 h-3.5" />
          </Button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
            <div className="text-[11px] text-slate-500">Tỷ lệ đánh giá tiêu cực (NRR)</div>
            <div className="flex items-center gap-2 mt-1">
              <span className="text-xl font-bold text-slate-900 dark:text-white tabular-nums">
                {nrr}%
              </span>
              <Badge
                tone={
                  analytics?.nrr_risk_level === 'HIGH'
                    ? 'danger'
                    : analytics?.nrr_risk_level === 'MEDIUM'
                    ? 'warning'
                    : 'success'
                }
              >
                Rủi ro {analytics?.nrr_risk_level || 'LOW'}
              </Badge>
            </div>
          </div>
          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
            <div className="text-[11px] text-slate-500">Tín hiệu lệch Live / Video / Hoàn hàng</div>
            <div className="text-xl font-bold text-amber-600 dark:text-amber-400 mt-1 tabular-nums">
              {mismatch.count || 0} ca
            </div>
          </div>
          <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
            <div className="text-[11px] text-slate-500">Đơn 1–2★ chưa phản hồi</div>
            <div className="text-xl font-bold text-rose-600 dark:text-rose-400 mt-1 tabular-nums">
              {sla.unreplied_low_star || 0} / {sla.unreplied_total || 0}
            </div>
          </div>
        </div>

        {mismatch.samples?.length > 0 && (
          <div className="space-y-2">
            <div className="text-xs font-bold text-slate-700 dark:text-slate-200 flex items-center gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
              <span>Mẫu phàn nàn liên quan Live / Video cần kiểm tra kịch bản bán hàng</span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
              {mismatch.samples.slice(0, 4).map((s) => (
                <div
                  key={s.review_id}
                  className="p-2.5 rounded-xl border border-amber-200/80 dark:border-amber-800/60 bg-amber-50/40 dark:bg-amber-950/20 text-xs"
                >
                  <div className="font-semibold text-slate-800 dark:text-slate-200 flex items-center justify-between">
                    <span>{s.variation || s.product || s.review_id}</span>
                    <span>{s.rating ? `${s.rating}★` : ''}</span>
                  </div>
                  <p className="text-slate-600 dark:text-slate-300 mt-1 line-clamp-2">{s.text_raw}</p>
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>
    );
  }

  // Default: shopee
  const risk = analytics?.shop_rating_risk || {};
  const sla = analytics?.sla_summary || {};
  const skus = analytics?.variation_health || [];
  return (
    <Card className="space-y-4">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2.5">
          <ShopTypeIcon shopType="shopee" size="md" />
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white">
              Bảng kiểm soát Shopee — Điểm Sao Shop, SLA & SKU/Phân loại
            </h3>
            <p className="text-xs text-slate-500">
              Theo dõi rủi ro điểm sao tổng thể, đơn 1–2★ quá hạn trả lời và phân loại sản phẩm có tỷ lệ lỗi cao.
            </p>
          </div>
        </div>
        <Button size="sm" variant="primary" onClick={() => onNavigateTab?.('reviews')}>
          <Sparkles className="w-3.5 h-3.5" />
          <span>Auto-Reply 5★ & Xử lý SLA</span>
        </Button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
          <div className="text-[11px] text-slate-500 flex items-center gap-1">
            <Star className="w-3.5 h-3.5 text-amber-500" />
            <span>Điểm Sao & Rủi ro Shopee</span>
          </div>
          <div className="flex items-center gap-2 mt-1">
            <span className="text-xl font-bold text-slate-900 dark:text-white tabular-nums">
              {risk.avg_rating !== null && risk.avg_rating !== undefined ? `${risk.avg_rating}★` : '—'}
            </span>
            <Badge
              tone={
                risk.risk_level === 'HIGH'
                  ? 'danger'
                  : risk.risk_level === 'MEDIUM'
                  ? 'warning'
                  : 'success'
              }
            >
              {risk.low_star_pct ?? 0}% đơn 1–2★
            </Badge>
          </div>
        </div>
        <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
          <div className="text-[11px] text-slate-500 flex items-center gap-1">
            <Clock className="w-3.5 h-3.5 text-rose-500" />
            <span>Đơn 1–2★ chưa phản hồi</span>
          </div>
          <div className="text-xl font-bold text-rose-600 dark:text-rose-400 mt-1 tabular-nums">
            {sla.unreplied_low_star || 0} / {sla.unreplied_total || 0}
          </div>
        </div>
        <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
          <div className="text-[11px] text-slate-500">Đánh giá 5★ sạch sẵn sàng Auto-Reply</div>
          <div className="text-xl font-bold text-emerald-600 dark:text-emerald-400 mt-1 tabular-nums">
            {sla.five_star_auto_eligible || 0}
          </div>
        </div>
      </div>

      {skus.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-slate-500">
                <th className="py-2 pr-3 font-semibold">Sản phẩm / Phân loại (Variation)</th>
                <th className="py-2 px-3 font-semibold text-right">Đánh giá</th>
                <th className="py-2 px-3 font-semibold text-right">Điểm TB</th>
                <th className="py-2 pl-3 font-semibold text-right">Tỷ lệ chê</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {skus.slice(0, 5).map((sku, idx) => (
                <tr key={`${sku.product}-${sku.variation}-${idx}`}>
                  <td className="py-2 pr-3 font-medium text-slate-800 dark:text-slate-200">
                    {sku.product} — <span className="text-indigo-600 dark:text-indigo-400">{sku.variation}</span>
                  </td>
                  <td className="py-2 px-3 text-right tabular-nums">{sku.total_reviews}</td>
                  <td className="py-2 px-3 text-right tabular-nums">
                    {sku.avg_rating ? `${Number(sku.avg_rating).toFixed(2)}★` : '—'}
                  </td>
                  <td className="py-2 pl-3 text-right tabular-nums text-rose-600 font-semibold">
                    {sku.negative_rate_pct ?? 0}%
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
