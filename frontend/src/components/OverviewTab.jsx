import React, { useEffect, useState } from 'react';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from 'recharts';
import {
  MessageSquare,
  Star,
  AlertTriangle,
  EyeOff,
  TrendingUp,
  Scale,
  Calendar,
  Sparkles,
  Loader2,
} from 'lucide-react';
import { api } from '../api/client';
import {
  ASPECT_META,
  getAspectLabel,
  getAspectShortLabel,
  getChannelMeta,
  getShopTypeMeta,
} from '../constants/taxonomy';
import {
  Card,
  SectionHeader,
  StatCard,
  Badge,
  InfoTip,
  EmptyState,
  Button,
  LoadingState,
  BackendErrorState,
} from './ui';
import AspectHealthList from './AspectHealthList';
import ChannelWorkspacePanel from './ChannelWorkspacePanel';
import ShopTypeIcon from './ShopTypeIcon';

export default function OverviewTab({
  overview,
  scenarioTag,
  shopInfo = null,
  userRole = 'owner',
  loadingOverview,
  loadError,
  onRetry,
  onAnalysisDone,
  darkMode,
  onNavigateReviewsWithAspect,
  onNavigateTab,
  showToast,
}) {
  const [trendPeriod, setTrendPeriod] = useState('month');
  const [trendAspect, setTrendAspect] = useState('');
  const [trends, setTrends] = useState([]);
  const [loadingTrends, setLoadingTrends] = useState(true);
  const [trendError, setTrendError] = useState(null);
  const [runningAnalysis, setRunningAnalysis] = useState(false);

  const loadTrends = React.useCallback(() => {
    if (!scenarioTag) {
      setTrends([]);
      setTrendError(null);
      setLoadingTrends(false);
      return () => {};
    }
    let active = true;
    setLoadingTrends(true);
    setTrendError(null);
    api
      .getTrends(scenarioTag, trendPeriod, trendAspect, 2)
      .then((res) => {
        if (active) {
          const normalized = (res.trends || []).map((d) => ({
            ...d,
            pos_pct:
              d.pos_pct !== undefined
                ? d.pos_pct
                : d.total > 0
                ? Number(((Number(d.pos_count || 0) / d.total) * 100).toFixed(1))
                : 0,
          }));
          setTrends(normalized);
        }
      })
      .catch((err) => {
        if (active) {
          setTrends([]);
          setTrendError(err.message || 'Không thể tải dữ liệu xu hướng theo thời gian');
        }
      })
      .finally(() => {
        if (active) setLoadingTrends(false);
      });
    return () => {
      active = false;
    };
  }, [scenarioTag, trendPeriod, trendAspect]);

  useEffect(() => {
    return loadTrends();
  }, [loadTrends]);

  const handleRunOverviewAnalysis = async () => {
    if (!scenarioTag) return;
    try {
      setRunningAnalysis(true);
      const res = await api.runAnalysis({
        scenario_tag: scenarioTag,
        analyzer_method: 'auto',
        min_n: 3,
        async_mode: false,
      });
      await (onAnalysisDone || onRetry)?.();
      loadTrends();
      const unparsed = res?.unparsed_count ?? 0;
      showToast?.(
        unparsed > 0
          ? `Đã phân tích AI xong ${unparsed} đánh giá mới và cập nhật số liệu Tổng quan.`
          : 'Đã cập nhật lại toàn bộ thống kê Tổng quan từ cơ sở dữ liệu.',
        'success'
      );
    } catch (err) {
      showToast?.(err.message || 'Không thể chạy phân tích AI cho Tổng quan', 'error');
    } finally {
      setRunningAnalysis(false);
    }
  };

  const hiddenComplaintsRaw = overview?.hidden_complaints;
  const totalReviewsCount = overview?.total_reviews ?? 0;

  const normHidden = React.useMemo(() => {
    if (Array.isArray(hiddenComplaintsRaw)) {
      const items = hiddenComplaintsRaw;
      const rids = new Set(items.map((x) => x.review_id));
      const counts = {};
      items.forEach((x) => {
        counts[x.aspect] = (counts[x.aspect] || 0) + 1;
      });
      const top = Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .map(([aspect, count]) => ({ aspect, count }));
      return {
        hidden_count: rids.size,
        high_rating_total: totalReviewsCount,
        top_hidden_aspects: top,
        items,
      };
    }
    return hiddenComplaintsRaw || {};
  }, [hiddenComplaintsRaw, totalReviewsCount]);

  if (!loadingOverview && loadError && !overview) {
    return <BackendErrorState message={loadError} onRetry={onRetry} />;
  }

  if (loadingOverview || !overview) {
    return (
      <div className="space-y-5">
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
          <StatCard loading label="Tổng lượt đánh giá" tone="indigo" />
          <StatCard loading label="Điểm sao trung bình" tone="emerald" />
          <StatCard loading label="Tỷ lệ phàn nàn" tone="rose" />
          <StatCard loading label="Phàn nàn ẩn (4–5★)" tone="amber" />
        </div>
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
          <Card className="xl:col-span-7">
            <LoadingState compact title="Đang tải phân tích 8 khía cạnh..." className="h-72" />
          </Card>
          <Card className="xl:col-span-5">
            <LoadingState compact title="Đang tải xu hướng theo thời gian..." className="h-72" />
          </Card>
        </div>
        <Card>
          <LoadingState compact title="Đang tải bảng so sánh các kênh phản hồi..." />
        </Card>
      </div>
    );
  }

  const {
    total_reviews = 0,
    rated_reviews = 0,
    avg_rating = null,
    positive_reviews = 0,
    negative_reviews = 0,
    negative_rate_pct = 0,
    negative_ci_95 = [0, 0],
    platform_counts = {},
    aspect_stats = [],
    platform_comparison = [],
    sku_breakdown = [],
  } = overview;

  const shopType = String(
    shopInfo?.shop_type || overview?.shop_type || shopInfo?.platforms?.[0] || 'shopee'
  ).toLowerCase();
  const activeChannelEntries = Object.entries(platform_counts || {}).filter(
    ([, cnt]) => Number(cnt || 0) > 0
  );
  const displayChannelEntries =
    activeChannelEntries.length > 1
      ? activeChannelEntries
      : [[shopType, Number(platform_counts?.[shopType] ?? total_reviews ?? 0)]];

  const posRatePct =
    total_reviews > 0 ? ((positive_reviews / total_reviews) * 100).toFixed(1) : '0.0';

  const axisColor = darkMode ? '#94A3B8' : '#64748B';
  const gridColor = darkMode ? '#334155' : '#E2E8F0';

  return (
    <div className="space-y-5">
      {/* Row 1: 4 Executive KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <StatCard
          label="Tổng lượt đánh giá"
          value={total_reviews.toLocaleString('vi-VN')}
          unit="phản hồi"
          icon={MessageSquare}
          tone="indigo"
          footer={
            <div className="flex items-center gap-1.5 flex-wrap">
              {displayChannelEntries.map(([platKey, cnt]) => {
                const chMeta =
                  platKey === shopType ? getShopTypeMeta(platKey) : getChannelMeta(platKey);
                return (
                  <span
                    key={platKey}
                    className={`inline-flex items-center gap-1.5 ${chMeta.badgeClass}`}
                  >
                    <ShopTypeIcon shopType={platKey} size="xs" />
                    <span>
                      {chMeta.shortLabel}: {cnt}
                    </span>
                  </span>
                );
              })}
            </div>
          }
        />

        <StatCard
          label="Điểm sao trung bình"
          value={avg_rating !== null && avg_rating !== undefined ? Number(avg_rating).toFixed(2) : 'N/A'}
          unit={avg_rating !== null && avg_rating !== undefined ? `/ 5.0 ★ (${rated_reviews || total_reviews})` : 'không kèm sao'}
          icon={Star}
          tone="emerald"
          footer={
            <div className="flex items-center justify-between gap-2 text-slate-600 dark:text-slate-300">
              <span className="shrink-0">Khách hài lòng:</span>
              <strong className="text-emerald-600 dark:text-emerald-400 tabular-nums whitespace-nowrap">
                {posRatePct}% ({positive_reviews} bài)
              </strong>
            </div>
          }
        />

        <StatCard
          label="Tỷ lệ phàn nàn"
          value={`${negative_rate_pct}%`}
          unit={`(${negative_reviews} bài)`}
          tooltip={`Khoảng tin cậy thống kê Wilson 95%: từ ${negative_ci_95[0]}% đến ${negative_ci_95[1]}%. Số liệu được tính trực tiếp từ cơ sở dữ liệu.`}
          icon={AlertTriangle}
          tone="rose"
          footer={
            <div className="flex items-center justify-between gap-2 text-slate-500 dark:text-slate-400">
              <span className="shrink-0">Ước lượng 95%:</span>
              <span className="font-semibold text-slate-700 dark:text-slate-200 tabular-nums whitespace-nowrap">
                {negative_ci_95[0]}% – {negative_ci_95[1]}%
              </span>
            </div>
          }
        />

        <StatCard
          label="Phàn nàn ẩn (4–5★)"
          value={normHidden.hidden_count || 0}
          unit={`/ ${normHidden.high_rating_total || 0} bài 4–5★`}
          tooltip="Các đánh giá khách chấm 4 hoặc 5 sao nhưng nội dung bình luận lại nhắc tới nhược điểm của sản phẩm."
          icon={EyeOff}
          tone="amber"
          footer={
            <div className="flex items-center justify-between gap-2 text-slate-500 dark:text-slate-400">
              <span className="shrink-0">Vấn đề ẩn chính:</span>
              <strong className="text-amber-700 dark:text-amber-300 truncate">
                {normHidden.top_hidden_aspects?.[0]
                  ? getAspectShortLabel(normHidden.top_hidden_aspects[0].aspect)
                  : 'Không có'}
              </strong>
            </div>
          }
        />
      </div>

      {/* Channel-specific workspace controls & analytics for 5 shop_types */}
      <ChannelWorkspacePanel
        scenarioTag={scenarioTag}
        shopInfo={shopInfo}
        onNavigateTab={onNavigateTab}
        showToast={showToast}
      />

      {/* Row 2: Aspect Health List + Sentiment Trend */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
        {/* Left: 8 Aspects Health List */}
        <Card className="xl:col-span-7">
          <SectionHeader
            title="Khách hàng đánh giá từng khía cạnh thế nào?"
            subtitle="Xếp hạng từ khía cạnh bị phàn nàn nhiều nhất đến ít nhất để ưu tiên cải thiện"
            actions={
              userRole !== 'cskh' && (
                <Button
                  variant="primary"
                  size="sm"
                  disabled={runningAnalysis || !scenarioTag}
                  onClick={handleRunOverviewAnalysis}
                >
                  {runningAnalysis ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="w-3.5 h-3.5" />
                  )}
                  <span>{runningAnalysis ? 'Đang phân tích...' : 'Phân tích AI'}</span>
                </Button>
              )
            }
          />
          <AspectHealthList
            aspectStats={aspect_stats}
            onSelectAspect={onNavigateReviewsWithAspect}
          />
        </Card>

        {/* Right: Historical Sentiment Trend */}
        <Card className="xl:col-span-5 space-y-4">
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <TrendingUp className="w-5 h-5 text-indigo-600 dark:text-indigo-400 shrink-0" />
                <h2 className="text-base font-semibold text-slate-900 dark:text-white truncate">
                  Xu hướng theo thời gian
                </h2>
              </div>

              <div className="inline-flex rounded-lg bg-slate-100 dark:bg-slate-800 p-0.5 text-xs shrink-0">
                <button
                  type="button"
                  onClick={() => setTrendPeriod('month')}
                  className={`px-2.5 py-1 rounded-md font-semibold transition ${
                    trendPeriod === 'month'
                      ? 'bg-white dark:bg-slate-900 shadow-sm text-slate-900 dark:text-white'
                      : 'text-slate-500'
                  }`}
                >
                  Tháng
                </button>
                <button
                  type="button"
                  onClick={() => setTrendPeriod('week')}
                  className={`px-2.5 py-1 rounded-md font-semibold transition ${
                    trendPeriod === 'week'
                      ? 'bg-white dark:bg-slate-900 shadow-sm text-slate-900 dark:text-white'
                      : 'text-slate-500'
                  }`}
                >
                  Tuần
                </button>
              </div>
            </div>

            <div className="flex items-center justify-between gap-2">
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Biến động tỷ lệ phàn nàn qua các kỳ
              </p>
              <select
                aria-label="Lọc xu hướng theo khía cạnh"
                value={trendAspect}
                onChange={(e) => setTrendAspect(e.target.value)}
                className="h-8 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-700 dark:text-slate-200 px-2.5"
              >
                <option value="">Tất cả khía cạnh</option>
                {Object.keys(ASPECT_META)
                  .filter((k) => k !== 'GENERAL')
                  .map((k) => (
                    <option key={k} value={k}>
                      {getAspectShortLabel(k)}
                    </option>
                  ))}
              </select>
            </div>
          </div>

          {loadingTrends ? (
            <LoadingState compact title="Đang tải biểu đồ xu hướng..." className="h-64" />
          ) : trendError ? (
            <EmptyState
              icon={AlertTriangle}
              title="Không tải được biểu đồ xu hướng"
              description={trendError}
              action={
                <Button variant="secondary" size="sm" onClick={loadTrends}>
                  Thử tải lại
                </Button>
              }
            />
          ) : trends.length === 0 ? (
            <EmptyState
              icon={Calendar}
              title="Chưa có dữ liệu theo kỳ"
              description="Không có đủ đánh giá có ngày tháng cho bộ lọc hiện tại."
            />
          ) : trends.length === 1 ? (
            /* Single Period Graceful Summary Card instead of a lonely dot chart */
            <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-800 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-500 dark:text-slate-400">
                  Kỳ ghi nhận duy nhất:{' '}
                  <strong className="text-slate-800 dark:text-white">{trends[0].period}</strong>
                </span>
                <Badge tone="neutral">{trends[0].total} ý kiến</Badge>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200/60 dark:border-slate-800">
                  <div className="text-xs text-slate-500">Tỷ lệ phàn nàn</div>
                  <div className="text-xl font-bold text-rose-600 dark:text-rose-400 tabular-nums mt-0.5">
                    {trends[0].neg_pct}%
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200/60 dark:border-slate-800">
                  <div className="text-xs text-slate-500">Tỷ lệ khen ngợi</div>
                  <div className="text-xl font-bold text-emerald-600 dark:text-emerald-400 tabular-nums mt-0.5">
                    {trends[0].pos_pct}%
                  </div>
                </div>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
                Bộ dữ liệu hiện tại tập trung trong kỳ <strong>{trends[0].period}</strong>. Đường xu hướng sẽ hiển thị khi có từ 2 kỳ thời gian trở lên (bạn có thể bấm sang chế độ xem theo <strong>Tuần</strong> hoặc chọn kịch bản <strong>real_shop</strong>).
              </p>
            </div>
          ) : (
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trends} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                  <defs>
                    <linearGradient id="negGradNew" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#F43F5E" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#F43F5E" stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id="posGradNew" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#10B981" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#10B981" stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke={gridColor} strokeOpacity={0.6} />
                  <XAxis dataKey="period" tick={{ fontSize: 11, fill: axisColor }} />
                  <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11, fill: axisColor }} />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (!active || !payload || !payload.length) return null;
                      const d = payload[0].payload;
                      return (
                        <div className="rounded-xl bg-slate-900 text-white p-3 text-xs space-y-1 shadow-xl border border-slate-700">
                          <div className="font-bold">
                            Kỳ {d.period} ({d.total} ý kiến)
                          </div>
                          <div className="text-rose-400 font-semibold">
                            Phàn nàn: {d.neg_pct}% (Ước lượng: {d.wilson_ci_low}%–{d.wilson_ci_high}%)
                          </div>
                          <div className="text-emerald-400 font-semibold">
                            Khen ngợi: {d.pos_pct}%
                          </div>
                        </div>
                      );
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Area
                    type="monotone"
                    dataKey="neg_pct"
                    name="Phàn nàn (%)"
                    stroke="#F43F5E"
                    strokeWidth={2.5}
                    fillOpacity={1}
                    fill="url(#negGradNew)"
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="pos_pct"
                    name="Khen ngợi (%)"
                    stroke="#10B981"
                    strokeWidth={2}
                    fillOpacity={1}
                    fill="url(#posGradNew)"
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>
      </div>

      {/* Row 3: Multi-Channel Experience Comparison (only shown when multi-channel data exists) */}
      {platform_comparison.length > 0 && (
        <Card>
          <SectionHeader
            icon={Scale}
            title={
              platform_comparison[0].channel_a_label &&
              platform_comparison[0].channel_b_label
                ? `So sánh trải nghiệm khách hàng: ${platform_comparison[0].channel_a_label} và ${platform_comparison[0].channel_b_label}`
                : 'So sánh trải nghiệm khách hàng giữa các kênh'
            }
            subtitle="Đối chiếu tỷ lệ phàn nàn ở từng khía cạnh để biết kênh nào đang gặp vấn đề cần ưu tiên xử lý"
          />

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-semibold">
                  <th className="py-2.5 px-3">Khía cạnh</th>
                  <th className="py-2.5 px-3">
                    {platform_comparison[0]?.channel_a_label || 'Shopee'} (Tỷ lệ chê)
                  </th>
                  <th className="py-2.5 px-3">
                    {platform_comparison[0]?.channel_b_label || 'TikTok Shop'} (Tỷ lệ chê)
                  </th>
                  <th className="py-2.5 px-3">Kết luận &amp; Gợi ý</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {platform_comparison.map((row) => {
                  const chALabel = row.channel_a_label || getChannelMeta(row.channel_a || 'shopee').label;
                  const chBLabel = row.channel_b_label || getChannelMeta(row.channel_b || 'tiktok').label;
                  const chANeg = row.channel_a_neg_pct ?? row.shopee_neg_pct;
                  const chATot = row.channel_a_total ?? row.shopee_total;
                  const chACi = row.channel_a_ci_95 ?? row.shopee_ci_95;
                  const chBNeg = row.channel_b_neg_pct ?? row.tiktok_neg_pct;
                  const chBTot = row.channel_b_total ?? row.tiktok_total;
                  const chBCi = row.channel_b_ci_95 ?? row.tiktok_ci_95;
                  const higherLabel =
                    row.higher_platform && row.higher_platform !== 'equal'
                      ? getChannelMeta(row.higher_platform).label
                      : '';
                  const statTooltip = `Độ lệch: ${row.gap_pct}% | Kiểm định thống kê z = ${row.z_score}, p = ${row.p_value}. ${chALabel} 95% CI: [${chACi?.[0]}%–${chACi?.[1]}%], ${chBLabel} 95% CI: [${chBCi?.[0]}%–${chBCi?.[1]}%].`;

                  let summaryLabel = 'Các kênh tương đương nhau';
                  let summaryTone = 'neutral';
                  if (row.significant && higherLabel) {
                    summaryLabel = `${higherLabel} phàn nàn cao hơn rõ rệt (+${row.gap_pct}%)`;
                    summaryTone = 'danger';
                  } else if (row.gap_pct >= 10 && higherLabel) {
                    summaryLabel = `${higherLabel} cao hơn ${row.gap_pct}% (chưa đủ mẫu kết luận)`;
                    summaryTone = 'warning';
                  }

                  return (
                    <tr
                      key={row.aspect}
                      className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40 transition"
                    >
                      <td className="py-3 px-3 font-semibold text-slate-900 dark:text-white">
                        {getAspectLabel(row.aspect)}
                      </td>
                      <td className="py-3 px-3 tabular-nums">
                        <span className="font-bold text-orange-600 dark:text-orange-400">
                          {chANeg}%
                        </span>{' '}
                        <span className="text-xs text-slate-400">
                          ({chATot} ý kiến)
                        </span>
                      </td>
                      <td className="py-3 px-3 tabular-nums">
                        <span className="font-bold text-cyan-600 dark:text-cyan-400">
                          {chBNeg}%
                        </span>{' '}
                        <span className="text-xs text-slate-400">
                          ({chBTot} ý kiến)
                        </span>
                      </td>
                      <td className="py-3 px-3">
                        <div className="flex items-center gap-2">
                          <Badge tone={summaryTone}>{summaryLabel}</Badge>
                          <InfoTip text={statTooltip} />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {sku_breakdown.length > 0 && (
        <Card>
          <SectionHeader
            title="Xếp hạng rủi ro theo SKU & Phân loại hàng"
            subtitle="Phát hiện phân loại (size/màu) có tỷ lệ phàn nàn hoặc bất thường cao nhất"
          />
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-xs uppercase text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 px-3">Sản phẩm / SKU</th>
                  <th className="py-2.5 px-3">Phân loại</th>
                  <th className="py-2.5 px-3">Đánh giá</th>
                  <th className="py-2.5 px-3">Điểm TB</th>
                  <th className="py-2.5 px-3">Tỷ lệ chê (95% CI)</th>
                  <th className="py-2.5 px-3">Vấn đề chính</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {sku_breakdown.map((sku) => (
                  <tr
                    key={`${sku.product}__${sku.variation}`}
                    className="hover:bg-slate-50/80 dark:hover:bg-slate-800/40 transition"
                  >
                    <td className="py-2.5 px-3 font-medium text-slate-900 dark:text-white">
                      {sku.product}
                    </td>
                    <td className="py-2.5 px-3 text-slate-600 dark:text-slate-300">
                      {sku.variation}
                    </td>
                    <td className="py-2.5 px-3 tabular-nums">{sku.total_reviews}</td>
                    <td className="py-2.5 px-3 tabular-nums">
                      {sku.avg_rating !== null && sku.avg_rating !== undefined ? `${sku.avg_rating}★` : '—'}
                    </td>
                    <td className="py-2.5 px-3 tabular-nums">
                      <Badge tone={sku.negative_rate_pct >= 30 ? 'danger' : 'neutral'}>
                        {sku.negative_rate_pct}% ({sku.wilson_ci_low}%–{sku.wilson_ci_high}%)
                      </Badge>
                    </td>
                    <td className="py-2.5 px-3 text-xs text-slate-500">
                      {sku.top_negative_aspect
                        ? getAspectShortLabel(sku.top_negative_aspect)
                        : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
