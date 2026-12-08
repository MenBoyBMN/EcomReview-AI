import React, { useEffect, useState, useCallback } from 'react';
import {
  Search,
  Star,
  UserPlus,
  UserCheck,
  CheckCircle2,
  RotateCcw,
  RefreshCw,
  UploadCloud,
  AlertTriangle,
  ShieldCheck,
  ShieldAlert,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Send,
  MessageSquareText,
  History,
  Download,
  MessageCircle,
  PhoneCall,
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
  Button,
  Badge,
  EmptyState,
  LoadingState,
  BackendErrorState,
} from './ui';
import AssignReviewModal from './AssignReviewModal';
import FacebookMessengerPanel from './FacebookMessengerPanel';

const ASSIGNMENT_STATUS_META = {
  OPEN: { label: 'Chờ CSKH nhận', tone: 'warning' },
  IN_PROGRESS: { label: 'CSKH đang xử lý', tone: 'info' },
  PENDING_APPROVAL: { label: 'Chờ tôi duyệt', tone: 'warning' },
  NEEDS_REVISION: { label: 'Đã trả lại sửa', tone: 'danger' },
  DONE: { label: 'Hoàn tất', tone: 'success' },
};

export default function OwnerReviewsTab({
  scenarioTag,
  shopInfo = null,
  initialAspect = '',
  onClearInitialAspect,
  focusReviewId = '',
  onClearFocusReviewId,
  onOpenUploadModal,
  showToast,
  refreshTrigger,
}) {
  const shopType = String(shopInfo?.shop_type || shopInfo?.platforms?.[0] || 'shopee').toLowerCase();
  const typeMeta = getShopTypeMeta(shopType);
  const [ownerSubTab, setOwnerSubTab] = useState('reviews'); // 'reviews' | 'messenger'
  const [platform, setPlatform] = useState('');
  const [intentFilter, setIntentFilter] = useState('');
  const [branchFilter, setBranchFilter] = useState('');
  const [branches, setBranches] = useState([]);
  const [aspect, setAspect] = useState(initialAspect || '');
  const [polarity, setPolarity] = useState('');
  const [ratingFilter, setRatingFilter] = useState('');
  const [queueFilter, setQueueFilter] = useState('');
  const [searchText, setSearchText] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [anomalyOnly, setAnomalyOnly] = useState(false);
  const [limit] = useState(15);
  const [offset, setOffset] = useState(0);

  const [reviews, setReviews] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [queueSummary, setQueueSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [syncingMarket, setSyncingMarket] = useState(false);

  // Delegation & Approval states
  const [assignModalReview, setAssignModalReview] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [returningReviewId, setReturningReviewId] = useState(null);
  const [returnFeedbackText, setReturnFeedbackText] = useState('');
  const [openHistoryIds, setOpenHistoryIds] = useState(() => new Set());
  const [replyHistoryMap, setReplyHistoryMap] = useState({});

  useEffect(() => {
    setOffset(0);
    setOwnerSubTab('reviews');
    setIntentFilter('');
    setBranchFilter('');
    setQueueFilter('');
    setQueueSummary(null);
    setReturningReviewId(null);
    setReturnFeedbackText('');
    setOpenHistoryIds(new Set());
    setReplyHistoryMap({});
    if (shopType === 'offline_store' && scenarioTag) {
      api
        .getOfflineBranches(scenarioTag)
        .then((res) => setBranches(res?.branches || []))
        .catch(() => setBranches([]));
    } else {
      setBranches([]);
    }
  }, [scenarioTag, shopType]);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(searchText.trim()), 300);
    return () => clearTimeout(t);
  }, [searchText]);

  useEffect(() => {
    if (initialAspect) {
      setAspect(initialAspect);
      setOffset(0);
      onClearInitialAspect?.();
    }
  }, [initialAspect, onClearInitialAspect]);

  useEffect(() => {
    if (focusReviewId) {
      setSearchText(focusReviewId);
      setDebouncedQ(focusReviewId);
      setQueueFilter('');
      setPlatform('');
      setAspect('');
      setPolarity('');
      setRatingFilter('');
      setAnomalyOnly(false);
      setOffset(0);
      onClearFocusReviewId?.();
    }
  }, [focusReviewId, onClearFocusReviewId]);

  const fetchReviews = useCallback(() => {
    if (!scenarioTag) {
      setReviews([]);
      setTotalCount(0);
      setLoading(false);
      return () => {};
    }
    let active = true;
    setLoading(true);
    setLoadError(null);

    const parsedRating = ['1', '2', '3', '4', '5'].includes(ratingFilter)
      ? Number(ratingFilter)
      : '';
    const parsedMaxRating = ratingFilter === 'low' ? 2 : '';
    const isUnrated = ratingFilter === 'unrated';
    const isSla = queueFilter === 'SLA_OVERDUE';
    const apiQueue = isSla ? '' : queueFilter;

    api
      .getReviews({
        scenarioTag,
        platform,
        aspect,
        polarity,
        rating: parsedRating,
        maxRating: parsedMaxRating,
        unratedOnly: isUnrated,
        slaOverdueOnly: isSla,
        anomalyOnly,
        intentType: intentFilter,
        branchName: branchFilter,
        q: debouncedQ,
        queue: apiQueue,
        sort: 'priority',
        limit,
        offset,
      })
      .then((res) => {
        if (!active) return;
        const items = res.reviews || [];
        setReviews(items);
        setTotalCount(res.total_count ?? items.length);
        if (res.queue_summary) setQueueSummary(res.queue_summary);
      })
      .catch((err) => {
        if (active) {
          const msg = err.message || 'Không thể tải danh sách đánh giá';
          setLoadError(msg);
          showToast?.(msg, 'error');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [
    scenarioTag,
    platform,
    aspect,
    polarity,
    ratingFilter,
    queueFilter,
    anomalyOnly,
    intentFilter,
    branchFilter,
    debouncedQ,
    limit,
    offset,
    showToast,
  ]);

  useEffect(() => {
    const cancel = fetchReviews();
    return () => cancel?.();
  }, [fetchReviews, refreshTrigger]);

  const handleSyncMarketplace = async () => {
    try {
      setSyncingMarket(true);
      const res = await api.getShopConnectors(scenarioTag);
      const active = res?.connections || [];
      if (active.length === 0) {
        showToast?.(`Chưa có kết nối ${typeMeta.label}. Hãy cấu hình trong mục Cài đặt gian hàng.`, 'info');
        return;
      }
      await Promise.all(active.map((c) => api.syncShopConnector(scenarioTag, c.platform, {})));
      showToast?.(`Đã đồng bộ đánh giá mới từ ${active.length} sàn kết nối!`, 'success');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Đồng bộ đánh giá từ sàn thất bại', 'error');
    } finally {
      setSyncingMarket(false);
    }
  };

  const handleApproveAndSend = async (reviewId, replyId) => {
    try {
      setBusyId(`approve_${replyId}`);
      await api.updateReplyStatus(replyId, 'SENT');
      showToast?.(`Đã duyệt & gửi phản hồi cho #${reviewId}!`, 'success');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Không thể duyệt & gửi phản hồi', 'error');
    } finally {
      setBusyId(null);
    }
  };

  const handleReturnForRevision = async (reviewId) => {
    const fb = returnFeedbackText.trim();
    if (!fb) {
      showToast?.('Vui lòng nhập góp ý để CSKH biết cần sửa gì.', 'error');
      return;
    }
    try {
      setBusyId(`return_${reviewId}`);
      await api.updateReviewCase(reviewId, {
        scenario_tag: scenarioTag,
        status: 'NEEDS_REVISION',
        owner_feedback: fb,
      });
      showToast?.(`Đã trả lại đánh giá #${reviewId} cho CSKH chỉnh sửa!`, 'info');
      setReturningReviewId(null);
      setReturnFeedbackText('');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Không thể trả lại ca cho CSKH', 'error');
    } finally {
      setBusyId(null);
    }
  };

  const handleRetryPush = async (replyId) => {
    try {
      setBusyId(`retry_${replyId}`);
      await api.retryPushReply(replyId);
      showToast?.('Đã gửi lại yêu cầu đẩy phản hồi lên sàn!', 'success');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Không thể đẩy phản hồi lên sàn', 'error');
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleHistory = async (reviewId) => {
    if (openHistoryIds.has(reviewId)) {
      setOpenHistoryIds((prev) => {
        const next = new Set(prev);
        next.delete(reviewId);
        return next;
      });
      return;
    }
    try {
      const res = await api.getReviewReplies(reviewId, scenarioTag);
      setReplyHistoryMap((prev) => ({ ...prev, [reviewId]: res.replies || [] }));
      setOpenHistoryIds((prev) => new Set(prev).add(reviewId));
    } catch (err) {
      showToast?.(err.message || 'Không thể tải lịch sử phản hồi', 'error');
    }
  };

  const toggleTile = (key) => {
    setQueueFilter((prev) => (prev === key ? '' : key));
    setOffset(0);
  };

  const currentPage = Math.floor(offset / limit) + 1;

  return (
    <div className="space-y-5">
      {/* Owner Monitoring & Delegation KPI Strip */}
      {queueSummary && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {[
            {
              key: 'unassigned',
              label: 'Chưa giao CSKH',
              value: queueSummary.unassigned_count ?? 0,
              hint: 'Đơn chưa có nhân sự nhận',
              tone: 'indigo',
            },
            {
              key: 'urgent',
              label: 'Ca gấp / 1–2★',
              value: queueSummary.urgent_count ?? 0,
              hint: 'Cần ưu tiên giao xử lý sớm',
              tone: (queueSummary.urgent_count ?? 0) > 0 ? 'rose' : 'emerald',
            },
            {
              key: 'pending_approval',
              label: 'Chờ tôi duyệt',
              value: queueSummary.pending_approval_count ?? 0,
              hint: 'CSKH đã soạn, chờ Owner duyệt',
              tone: (queueSummary.pending_approval_count ?? 0) > 0 ? 'amber' : 'neutral',
            },
            {
              key: 'SLA_OVERDUE',
              label: 'Quá hạn SLA (>24h)',
              value: queueSummary.sla_overdue_count ?? 0,
              hint: 'Đơn ≤3★ chưa gửi quá 24 giờ',
              tone: (queueSummary.sla_overdue_count ?? 0) > 0 ? 'rose' : 'emerald',
            },
          ].map((tile) => {
            const active = queueFilter === tile.key;
            const valueColor =
              tile.tone === 'rose'
                ? 'text-rose-600 dark:text-rose-400'
                : tile.tone === 'amber'
                ? 'text-amber-600 dark:text-amber-400'
                : tile.tone === 'emerald'
                ? 'text-emerald-600 dark:text-emerald-400'
                : 'text-indigo-600 dark:text-indigo-400';
            return (
              <button
                key={tile.key}
                type="button"
                onClick={() => toggleTile(tile.key)}
                className={`text-left p-3.5 rounded-2xl border transition ${
                  active
                    ? 'bg-indigo-50/80 dark:bg-indigo-950/50 border-indigo-400 dark:border-indigo-600 ring-1 ring-indigo-500/30'
                    : 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700'
                }`}
              >
                <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                  {tile.label}
                </div>
                <div className={`text-2xl font-bold tabular-nums mt-0.5 ${valueColor}`}>
                  {tile.value}
                </div>
                <div className="text-[11px] text-slate-400 mt-0.5">{tile.hint}</div>
              </button>
            );
          })}
        </div>
      )}

      {/* Owner Filter & Actions Bar */}
      <Card className="space-y-4">
        <SectionHeader
          icon={MessageSquareText}
          title="Giám sát đánh giá & Giao việc cho CSKH"
          subtitle="Chủ shop xem toàn bộ phản hồi, giao ca kèm ghi chú cho CSKH phù hợp và duyệt các ca nhạy cảm"
          actions={
            <div className="flex items-center gap-2 flex-wrap">
              {shopType === 'facebook' && (
                <Button
                  variant={ownerSubTab === 'messenger' ? 'primary' : 'secondary'}
                  size="sm"
                  onClick={() => setOwnerSubTab((v) => (v === 'messenger' ? 'reviews' : 'messenger'))}
                >
                  <MessageCircle className="w-4 h-4" />
                  <span>{ownerSubTab === 'messenger' ? 'Xem Bình luận' : 'Hộp thư Messenger'}</span>
                </Button>
              )}
              <Button
                variant="secondary"
                size="sm"
                onClick={() =>
                  api
                    .exportShopReplies(scenarioTag, shopType === 'offline_store' ? 'xlsx' : 'csv')
                    .catch((err) => showToast?.(err.message, 'error'))
                }
              >
                <Download className="w-4 h-4" />
                <span>Xuất phản hồi</span>
              </Button>
              {typeMeta.supportsOAuthSync && (
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={syncingMarket}
                  onClick={handleSyncMarketplace}
                >
                  <RefreshCw className={`w-4 h-4 ${syncingMarket ? 'animate-spin' : ''}`} />
                  <span>{syncingMarket ? 'Đang đồng bộ...' : 'Đồng bộ kênh'}</span>
                </Button>
              )}
              {onOpenUploadModal && (
                <Button variant="primary" size="sm" onClick={onOpenUploadModal}>
                  <UploadCloud className="w-4 h-4" />
                  <span>
                    {typeMeta.allowManualEntry ? 'Thêm / Nhập Excel' : 'Nhập file Excel / CSV'}
                  </span>
                </Button>
              )}
            </div>
          }
        />

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={searchText}
              onChange={(e) => {
                setSearchText(e.target.value);
                setOffset(0);
              }}
              placeholder="Tìm nội dung, mã đơn, màu/size, tên CSKH..."
              className="w-full h-9 pl-9 pr-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>

          {shopType === 'facebook' ? (
            <select
              aria-label="Loại tương tác Facebook"
              value={intentFilter}
              onChange={(e) => {
                setIntentFilter(e.target.value);
                setOffset(0);
              }}
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="">Tất cả tương tác FB</option>
              <option value="lead">Khách hỏi mua (Lead)</option>
              <option value="complaint">Khiếu nại</option>
              <option value="review">Đánh giá sao</option>
              <option value="spam">Spam</option>
            </select>
          ) : shopType === 'offline_store' && branches.length > 0 ? (
            <select
              aria-label="Chọn chi nhánh"
              value={branchFilter}
              onChange={(e) => {
                setBranchFilter(e.target.value);
                setOffset(0);
              }}
              className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            >
              <option value="">Tất cả chi nhánh</option>
              {branches.map((b) => (
                <option key={b.id} value={b.name}>
                  {b.name}
                </option>
              ))}
            </select>
          ) : null}

          <select
            aria-label="Chọn khía cạnh"
            value={aspect}
            onChange={(e) => {
              setAspect(e.target.value);
              setOffset(0);
            }}
            className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
          >
            <option value="">Tất cả 8 khía cạnh</option>
            {Object.keys(ASPECT_META)
              .filter((k) => k !== 'GENERAL')
              .map((k) => (
                <option key={k} value={k}>
                  {getAspectLabel(k)}
                </option>
              ))}
          </select>

          <select
            aria-label="Cảm xúc"
            value={polarity}
            onChange={(e) => {
              setPolarity(e.target.value);
              setOffset(0);
            }}
            className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
          >
            <option value="">Mọi cảm xúc</option>
            <option value="negative">Phàn nàn (Tiêu cực)</option>
            <option value="positive">Khen ngợi (Tích cực)</option>
            <option value="neutral">Trung lập</option>
          </select>

          <select
            aria-label="Số sao"
            value={ratingFilter}
            onChange={(e) => {
              setRatingFilter(e.target.value);
              setOffset(0);
            }}
            className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
          >
            <option value="">Tất cả số sao</option>
            <option value="low">1–2★ / Tiêu cực (Ưu tiên CSKH)</option>
            <option value="unrated">Không kèm số sao</option>
            <option value="1">1★</option>
            <option value="2">2★</option>
            <option value="3">3★</option>
            <option value="4">4★</option>
            <option value="5">5★</option>
          </select>

          <select
            aria-label="Hàng đợi điều phối"
            value={queueFilter}
            onChange={(e) => {
              setQueueFilter(e.target.value);
              setOffset(0);
            }}
            className="h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
          >
            <option value="">Mọi trạng thái điều phối</option>
            <option value="unassigned">Chưa giao CSKH</option>
            <option value="urgent">Ca gấp / 1–2★</option>
            <option value="pending_approval">Chờ tôi duyệt</option>
            <option value="needs_revision">Đã trả lại sửa</option>
            <option value="SLA_OVERDUE">Quá hạn SLA (&gt;24h)</option>
            <option value="done">Đã xử lý xong</option>
          </select>
        </div>

        <div className="pt-1 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between flex-wrap gap-2 text-xs">
          <label className="inline-flex items-center gap-1.5 cursor-pointer text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={anomalyOnly}
              onChange={(e) => {
                setAnomalyOnly(e.target.checked);
                setOffset(0);
              }}
              className="rounded border-slate-300 text-indigo-600"
            />
            <span>Chỉ xem đánh giá bất thường (Spam / Seeding / Chê ẩn)</span>
          </label>
          {(platform || aspect || polarity || ratingFilter || queueFilter || anomalyOnly || searchText) && (
            <button
              type="button"
              onClick={() => {
                setPlatform('');
                setAspect('');
                setPolarity('');
                setRatingFilter('');
                setQueueFilter('');
                setAnomalyOnly(false);
                setSearchText('');
                setOffset(0);
              }}
              className="text-indigo-600 dark:text-indigo-400 font-semibold hover:underline"
            >
              Đặt lại bộ lọc
            </button>
          )}
        </div>
      </Card>

      {/* Messenger 2-way Panel when Owner toggles on Facebook */}
      {shopType === 'facebook' && ownerSubTab === 'messenger' ? (
        <FacebookMessengerPanel
          scenarioTag={scenarioTag}
          userRole="owner"
          showToast={showToast}
        />
      ) : loading ? (
        <Card>
          <LoadingState
            title="Đang tải danh sách đánh giá..."
            description="Đang lấy dữ liệu đánh giá và trạng thái giao việc CSKH"
          />
        </Card>
      ) : loadError && reviews.length === 0 ? (
        <BackendErrorState message={loadError} onRetry={fetchReviews} />
      ) : reviews.length === 0 ? (
        <Card>
          <EmptyState
            icon={Search}
            title="Không tìm thấy đánh giá nào phù hợp"
            description="Thử thay đổi bộ lọc hoặc từ khóa tìm kiếm."
          />
        </Card>
      ) : (
        <div className="space-y-3.5">
          {reviews.map((rev) => {
            const assign = rev.assignment;
            const draft = rev.latest_reply;
            const chMeta = getChannelMeta(rev.platform);
            const hasRating = rev.rating !== null && rev.rating !== undefined;
            const assignStatusMeta = assign
              ? ASSIGNMENT_STATUS_META[assign.status] || ASSIGNMENT_STATUS_META.OPEN
              : null;
            const isHistoryOpen = openHistoryIds.has(rev.review_id);
            const historyList = replyHistoryMap[rev.review_id] || [];

            return (
              <Card key={rev.review_id} className="space-y-3">
                {/* Header */}
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-xs font-bold px-2.5 py-0.5 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200">
                      #{rev.review_id}
                    </span>
                    <span className={chMeta.badgeClass}>{chMeta.label}</span>
                    {rev.variation && (
                      <span className="text-[11px] font-medium px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                        {rev.variation}
                      </span>
                    )}
                    {rev.intent_type && rev.intent_type !== 'review' && (
                      <Badge tone={rev.intent_type === 'lead' ? 'info' : rev.intent_type === 'complaint' ? 'danger' : 'neutral'}>
                        {rev.intent_type === 'lead'
                          ? 'Hỏi mua (Lead)'
                          : rev.intent_type === 'complaint'
                          ? 'Khiếu nại'
                          : 'Spam'}
                      </Badge>
                    )}
                    {rev.branch_name && <Badge tone="success">{rev.branch_name}</Badge>}
                    {rev.customer_contact && (
                      <Badge tone="neutral">
                        <PhoneCall className="w-3 h-3" /> {rev.customer_contact}
                      </Badge>
                    )}
                    {rev.is_hidden && <Badge tone="warning">Đã ẩn</Badge>}
                    {hasRating ? (
                      <div className="flex items-center gap-0.5 text-amber-400">
                        {Array.from({ length: rev.rating }).map((_, idx) => (
                          <Star key={idx} className="w-3.5 h-3.5 fill-amber-400" />
                        ))}
                      </div>
                    ) : (
                      <Badge tone="neutral">Không sao</Badge>
                    )}
                    {rev.sla_overdue && <Badge tone="danger">Quá hạn SLA 24h</Badge>}
                    {(rev.anomaly_flags || []).map((flag) => (
                      <Badge key={flag} tone="warning">
                        {flag === 'SPAM_REPEATED_CHARS'
                          ? 'Spam ký tự'
                          : flag === 'SEEDING_DUPLICATE'
                          ? 'Nghi seeding'
                          : 'Chê ẩn 4–5★'}
                      </Badge>
                    ))}
                    {rev.reply_status === 'SENT' && <Badge tone="success">Đã phản hồi khách</Badge>}
                    {rev.created_at && (
                      <span className="text-xs text-slate-400 tabular-nums">
                        {rev.created_at.slice(0, 10)}
                      </span>
                    )}
                  </div>

                  {/* Owner Primary Action: Giao cho CSKH / Đổi người */}
                  <div className="flex items-center gap-2 flex-wrap">
                    <Button
                      variant={assign?.assigned_to_user_id ? 'secondary' : 'primary'}
                      size="sm"
                      onClick={() => setAssignModalReview(rev)}
                    >
                      {assign?.assigned_to_user_id ? (
                        <>
                          <UserCheck className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                          <span>Đổi người ({assign.assigned_to_name})</span>
                        </>
                      ) : (
                        <>
                          <UserPlus className="w-3.5 h-3.5" />
                          <span>Giao cho CSKH</span>
                        </>
                      )}
                    </Button>
                  </div>
                </div>

                {/* Review Body */}
                <p className="text-sm text-slate-800 dark:text-slate-100 leading-relaxed">
                  “{rev.text_raw}”
                </p>

                {/* ABSA Opinions */}
                {rev.opinions && rev.opinions.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {rev.opinions.map((op, idx) => (
                      <Badge
                        key={idx}
                        tone={
                          op.polarity === 'negative'
                            ? 'danger'
                            : op.polarity === 'positive'
                            ? 'success'
                            : 'neutral'
                        }
                      >
                        <strong>{getAspectShortLabel(op.aspect)}:</strong> “{op.evidence}”
                      </Badge>
                    ))}
                  </div>
                )}

                {/* Assignment Status Banner */}
                {assign && (assign.assigned_to_user_id || assign.internal_note || assign.resolution_outcome) && (
                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200/80 dark:border-slate-700/80 text-xs space-y-1.5">
                    <div className="flex items-center gap-2 flex-wrap">
                      {assign.assigned_to_name && (
                        <span className="font-semibold text-slate-800 dark:text-slate-100">
                          Phụ trách: {assign.assigned_to_name}
                        </span>
                      )}
                      {assignStatusMeta && (
                        <Badge tone={assignStatusMeta.tone}>{assignStatusMeta.label}</Badge>
                      )}
                      {assign.priority === 'URGENT' && (
                        <Badge tone="danger">
                          <AlertTriangle className="w-3 h-3" /> Khẩn cấp
                        </Badge>
                      )}
                      {assign.require_owner_approval && (
                        <Badge tone="warning">
                          <ShieldAlert className="w-3 h-3" /> Bắt buộc Owner duyệt
                        </Badge>
                      )}
                      {assign.assignee_unavailable && (
                        <Badge tone="danger">
                          Nhân sự hiện không khả dụng — Cần giao lại
                        </Badge>
                      )}
                    </div>
                    {assign.owner_note && (
                      <div className="text-slate-600 dark:text-slate-300">
                        <strong>Chỉ đạo của bạn:</strong> {assign.owner_note}
                      </div>
                    )}
                    {assign.internal_note && (
                      <div className="text-slate-600 dark:text-slate-300">
                        <strong>Ghi chú CSKH:</strong> {assign.internal_note}
                      </div>
                    )}
                    {assign.resolution_outcome && (
                      <div className="text-emerald-700 dark:text-emerald-300 font-medium">
                        Kết quả xử lý: {assign.resolution_outcome}
                      </div>
                    )}
                  </div>
                )}

                {/* Owner Approval / Read-Only Reply View */}
                {draft && draft.status === 'PENDING_APPROVAL' && (
                  <div className="p-4 rounded-xl bg-amber-50/60 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/70 space-y-3">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div className="flex items-center gap-2 flex-wrap">
                        <Badge tone="warning">CSKH đã soạn — Chờ Owner duyệt</Badge>
                        {draft.guardrail_report?.passed ? (
                          <Badge tone="success">
                            <ShieldCheck className="w-3 h-3" /> Đạt 6/6 quy tắc G1–G6
                          </Badge>
                        ) : (
                          <Badge tone="danger">Vi phạm G1–G6</Badge>
                        )}
                      </div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <Button
                          variant="danger"
                          size="sm"
                          onClick={() => {
                            setReturningReviewId(
                              returningReviewId === rev.review_id ? null : rev.review_id
                            );
                            setReturnFeedbackText('');
                          }}
                        >
                          <RotateCcw className="w-3.5 h-3.5" />
                          <span>Trả lại CSKH sửa</span>
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={
                            busyId === `approve_${draft.reply_id}` ||
                            draft.guardrail_report?.passed === false
                          }
                          onClick={() => handleApproveAndSend(rev.review_id, draft.reply_id)}
                        >
                          {busyId === `approve_${draft.reply_id}` ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Send className="w-3.5 h-3.5" />
                          )}
                          <span>Duyệt &amp; Gửi sàn</span>
                        </Button>
                      </div>
                    </div>

                    <p className="text-sm text-slate-800 dark:text-slate-100 bg-white dark:bg-slate-900 p-3 rounded-xl border border-amber-200/70 dark:border-amber-800/50 leading-relaxed">
                      {draft.reply_text}
                    </p>

                    {returningReviewId === rev.review_id && (
                      <div className="space-y-2 pt-1">
                        <textarea
                          rows={2}
                          value={returnFeedbackText}
                          onChange={(e) => setReturnFeedbackText(e.target.value)}
                          placeholder="Nhập góp ý cho CSKH (VD: Bổ sung hướng dẫn xử lý qua kênh CSKH)..."
                          className="w-full text-xs sm:text-sm p-2.5 rounded-xl border border-rose-300 dark:border-rose-700 bg-white dark:bg-slate-900"
                        />
                        <div className="flex items-center justify-end gap-2">
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => {
                              setReturningReviewId(null);
                              setReturnFeedbackText('');
                            }}
                          >
                            Hủy
                          </Button>
                          <Button
                            variant="danger"
                            size="sm"
                            disabled={busyId === `return_${rev.review_id}`}
                            onClick={() => handleReturnForRevision(rev.review_id)}
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Xác nhận trả lại CSKH</span>
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {draft && draft.status === 'SENT' && (
                  <div className="p-3 rounded-xl bg-emerald-50/50 dark:bg-emerald-950/20 border border-emerald-200/70 dark:border-emerald-800/50 text-xs space-y-1.5">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div className="flex items-center gap-2">
                        <Badge tone="success">Đã gửi khách</Badge>
                        {draft.created_by && (
                          <span className="text-slate-500">bởi {draft.created_by}</span>
                        )}
                        {draft.external_sync_status === 'FAILED' && (
                          <Button
                            variant="danger"
                            size="sm"
                            disabled={busyId === `retry_${draft.reply_id}`}
                            onClick={() => handleRetryPush(draft.reply_id)}
                          >
                            <RefreshCw className="w-3 h-3" />
                            <span>Đẩy sàn lỗi — Thử lại</span>
                          </Button>
                        )}
                      </div>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleToggleHistory(rev.review_id)}
                      >
                        <History className="w-3.5 h-3.5" />
                        <span>{isHistoryOpen ? 'Ẩn lịch sử' : 'Lịch sử nháp'}</span>
                      </Button>
                    </div>
                    <p className="text-slate-700 dark:text-slate-200 leading-relaxed">
                      {draft.reply_text}
                    </p>
                    {isHistoryOpen && historyList.length > 0 && (
                      <div className="pt-2 border-t border-emerald-200/60 dark:border-emerald-800/40 space-y-1">
                        {historyList.map((h) => (
                          <div
                            key={h.id}
                            className="p-2 rounded-lg bg-white/80 dark:bg-slate-900/70 text-[11px] text-slate-600 dark:text-slate-300"
                          >
                            <span className="font-semibold">
                              #{h.id} • {h.status} • {h.created_by}
                            </span>
                            : {h.reply_text}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </Card>
            );
          })}

          {/* Pagination */}
          <div className="flex items-center justify-between pt-2">
            <span className="text-xs text-slate-500 tabular-nums">
              Trang {currentPage} / {Math.max(1, Math.ceil(totalCount / limit))} • Hiển thị{' '}
              {offset + 1} – {offset + reviews.length} / {totalCount} đánh giá
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset((p) => Math.max(0, p - limit))}
              >
                <ChevronLeft className="w-4 h-4" />
                <span>Trang trước</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={totalCount > 0 ? offset + limit >= totalCount : reviews.length < limit}
                onClick={() => setOffset((p) => p + limit)}
              >
                <span>Trang sau</span>
                <ChevronRight className="w-4 h-4" />
              </Button>
            </div>
          </div>
        </div>
      )}

      <AssignReviewModal
        isOpen={Boolean(assignModalReview)}
        onClose={() => setAssignModalReview(null)}
        scenarioTag={scenarioTag}
        review={assignModalReview}
        onAssigned={() => fetchReviews()}
        showToast={showToast}
      />
    </div>
  );
}

// CreBy: MenBoyBMN
