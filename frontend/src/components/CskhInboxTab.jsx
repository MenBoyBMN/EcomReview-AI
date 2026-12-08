import React, { useEffect, useState, useCallback, useMemo } from 'react';
import {
  Search,
  Star,
  Sparkles,
  Bot,
  Copy,
  Check,
  Send,
  ShieldCheck,
  ShieldAlert,
  AlertTriangle,
  History,
  RefreshCw,
  Loader2,
  SlidersHorizontal,
  ChevronLeft,
  ChevronRight,
  Lock,
  BookmarkCheck,
  FileText,
  Download,
  EyeOff,
  Eye,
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
import FacebookMessengerPanel from './FacebookMessengerPanel';
import ReplyTemplatesBar from './ReplyTemplatesBar';
import {
  Card,
  Button,
  Badge,
  EmptyState,
  LoadingState,
  BackendErrorState,
  Modal,
} from './ui';

const QUICK_MACROS = [
  {
    id: 'plastic_smell',
    label: 'Mùi nhựa mới',
    text: 'Dạ Shop xin chân thành cảm ơn Quý khách đã tin tưởng sản phẩm. Về mùi nhựa mới của chất liệu vải khi vừa mở túi, Quý khách vui lòng phơi ở nơi thoáng mát 1–2 ngày để mùi bay hết tự nhiên ạ. Nếu vẫn cần hỗ trợ thêm, Quý khách nhắn qua Chat sàn giúp Shop nhé ạ!',
  },
  {
    id: 'seam_zipper',
    label: 'Lỗi đường may / khóa',
    text: 'Dạ Shop rất lấy làm tiếc vì sản phẩm gặp sự cố về chất liệu vải, khóa kéo hoặc đường may chống thấm. Shop sẵn sàng hỗ trợ bảo hành đổi mới 1-1 ngay cho Quý khách qua cổng Chat chính thức của sàn ạ!',
  },
  {
    id: 'fit_size',
    label: 'Tư vấn / Đổi size',
    text: 'Dạ Shop cảm ơn Quý khách đã góp ý về kích cỡ sản phẩm. Quý khách vui lòng nhắn chiều cao và cân nặng qua Chat sàn để Shop kiểm tra và hỗ trợ đổi size vừa vặn nhất cho mình nhé ạ!',
  },
  {
    id: 'shipping',
    label: 'Giao hàng / Đóng gói',
    text: 'Dạ Shop chân thành xin lỗi Quý khách về trải nghiệm đóng gói và thời gian giao hàng chưa trọn vẹn. Shop đã làm việc lại với đơn vị vận chuyển và luôn sẵn sàng hỗ trợ kiểm tra đơn qua Chat sàn ạ!',
  },
  {
    id: 'thanks_5star',
    label: 'Cảm ơn 5★',
    text: 'Dạ Shop xin chân thành cảm ơn Quý khách đã tin tưởng ủng hộ và dành đánh giá 5 sao tuyệt vời cho sản phẩm ạ. Chúc Quý khách luôn có những chuyến đi bình an và an tâm trong mùa mưa này!',
  },
];

const RESOLUTION_OUTCOMES = [
  '',
  'Đã hướng dẫn khách sử dụng',
  'Đã hẹn đổi/bù sản phẩm',
  'Đang chờ khách phản hồi chat',
  'Đã báo lỗi cho Kho/Ops',
  'Khách hài lòng / Đã đóng ca',
];

const REPLY_INTENTS = [
  { id: 'general', label: 'Cân bằng' },
  { id: 'apologize_exchange', label: 'Xin lỗi & Đổi trả' },
  { id: 'guide_fix', label: 'Hướng dẫn khắc phục' },
  { id: 'thank_you', label: 'Cảm ơn' },
];

const OVERCLAIM_KWS = [
  'chống thấm 100%',
  'chống nước tuyệt đối',
  'không bao giờ thấm',
  'vĩnh viễn không rách',
  'bảo hành trọn đời',
];
const BRIBERY_KWS = [
  'tặng tiền đổi 5 sao',
  'hoàn tiền nếu đánh giá 5 sao',
  'xóa đánh giá 1 sao',
  'chuyển khoản ngoài sàn',
  'zalo cá nhân',
];
const PHONE_RE = /(?:\+84|0)(?:[\s.\-]?\d){8,10}/;
const EMAIL_RE = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/i;
const LINK_RE = /https?:\/\/|www\./i;
const MONEY_RE = /\b\d+(?:[.,]\d{3})*\s?(?:(?:k|đ|đồng|vnđ|vnd|nghìn|ngàn|triệu)\b|%)/i;

function evaluateClientGuardrails(text, shopType = 'shopee') {
  const clean = (text || '').trim();
  const lower = clean.toLowerCase();
  const warnings = [];
  const strictMarketplace = getShopTypeMeta(shopType).strictMarketplace;
  if (clean.length < 40 || clean.length > 600) {
    warnings.push(`G4: Độ dài ${clean.length}/40–600 ký tự`);
  }
  for (const kw of OVERCLAIM_KWS) {
    if (lower.includes(kw)) warnings.push(`G1: Tránh cam kết quá mức "${kw}"`);
  }
  const briberyOnly = strictMarketplace ? BRIBERY_KWS : BRIBERY_KWS.slice(0, 3);
  for (const kw of briberyOnly) {
    if (lower.includes(kw)) warnings.push(`G2: Vi phạm chính sách "${kw}"`);
  }
  if (strictMarketplace && (PHONE_RE.test(clean) || EMAIL_RE.test(clean) || LINK_RE.test(clean))) {
    warnings.push('G3: Không chèn SĐT, email hoặc link ngoài sàn');
  }
  if (MONEY_RE.test(clean)) {
    warnings.push('G6: Không tự ý hứa bồi thường số tiền/giảm % cụ thể');
  }
  return warnings;
}

export default function CskhInboxTab({
  scenarioTag,
  shopInfo = null,
  currentUser = null,
  initialAspect = '',
  onClearInitialAspect,
  focusReviewId = '',
  onClearFocusReviewId,
  showToast,
  refreshTrigger,
}) {
  const shopType = String(shopInfo?.shop_type || shopInfo?.platforms?.[0] || 'shopee').toLowerCase();
  const typeMeta = getShopTypeMeta(shopType);
  const [cskhSubTab, setCskhSubTab] = useState('comments'); // 'comments' | 'messenger'
  const [activeQueue, setActiveQueue] = useState('urgent');
  const [queueAutoPicked, setQueueAutoPicked] = useState(false);
  const [platform, setPlatform] = useState('');
  const [intentFilter, setIntentFilter] = useState('');
  const [branchFilter, setBranchFilter] = useState('');
  const [branches, setBranches] = useState([]);
  const [aspect, setAspect] = useState(initialAspect || '');
  const [polarity, setPolarity] = useState('');
  const [ratingFilter, setRatingFilter] = useState('');
  const [anomalyOnly, setAnomalyOnly] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [searchText, setSearchText] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [limit] = useState(20);
  const [offset, setOffset] = useState(0);

  const [reviews, setReviews] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [queueSummary, setQueueSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);

  const [selectedId, setSelectedId] = useState(null);
  const [selectedDetailOverride, setSelectedDetailOverride] = useState(null);

  // Composer & Case states
  const [replyIntent, setReplyIntent] = useState('general');
  const [editorText, setEditorText] = useState('');
  const [generatingMode, setGeneratingMode] = useState(null);
  const [submittingAction, setSubmittingAction] = useState(false);
  const [copiedId, setCopiedId] = useState(null);
  const [showHistory, setShowHistory] = useState(false);
  const [historyList, setHistoryList] = useState([]);

  const [internalNote, setInternalNote] = useState('');
  const [resolutionOutcome, setResolutionOutcome] = useState('');
  const [savingCase, setSavingCase] = useState(false);

  // Bulk & Sync states
  const [selectedBulkIds, setSelectedBulkIds] = useState(() => new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [syncingMarket, setSyncingMarket] = useState(false);
  const [autoReplyConfirmOpen, setAutoReplyConfirmOpen] = useState(false);
  const [privateReplyOpen, setPrivateReplyOpen] = useState(false);
  const [privateReplyText, setPrivateReplyText] = useState('');
  const [fbActionBusy, setFbActionBusy] = useState(false);

  useEffect(() => {
    setOffset(0);
    setCskhSubTab('comments');
    setIntentFilter('');
    setBranchFilter('');
    setQueueSummary(null);
    setQueueAutoPicked(false);
    setSelectedId(null);
    setSelectedDetailOverride(null);
    setSelectedBulkIds(new Set());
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
      setActiveQueue('');
      setShowFilters(true);
      setOffset(0);
      onClearInitialAspect?.();
    }
  }, [initialAspect, onClearInitialAspect]);

  // Focus specific review when jumping from NotificationBell
  useEffect(() => {
    if (!focusReviewId || !scenarioTag) return;
    let active = true;
    setSelectedId(focusReviewId);
    setActiveQueue('');
    setSearchText('');
    setDebouncedQ('');
    api
      .getReviews({ scenarioTag, reviewIds: focusReviewId, limit: 1 })
      .then((res) => {
        if (active && res?.reviews?.[0]) {
          setSelectedDetailOverride(res.reviews[0]);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (active) onClearFocusReviewId?.();
      });
    return () => {
      active = false;
    };
  }, [focusReviewId, scenarioTag, onClearFocusReviewId]);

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

    api
      .getReviews({
        scenarioTag,
        platform,
        aspect,
        polarity,
        rating: parsedRating,
        maxRating: parsedMaxRating,
        unratedOnly: isUnrated,
        anomalyOnly,
        intentType: intentFilter,
        branchName: branchFilter,
        q: debouncedQ,
        queue: activeQueue,
        sort: 'priority',
        limit,
        offset,
      })
      .then((res) => {
        if (!active) return;
        const items = res.reviews || [];
        setReviews(items);
        setTotalCount(res.total_count ?? items.length);
        if (res.queue_summary) {
          setQueueSummary(res.queue_summary);
          if (
            !queueAutoPicked &&
            !debouncedQ &&
            !focusReviewId &&
            (res.queue_summary.assigned_to_me_count || 0) > 0
          ) {
            setQueueAutoPicked(true);
            setActiveQueue('assigned_to_me');
          } else if (!queueAutoPicked) {
            setQueueAutoPicked(true);
          }
        }
        setSelectedId((prev) => {
          if (prev && items.some((x) => x.review_id === prev)) return prev;
          return items[0]?.review_id || null;
        });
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
    anomalyOnly,
    intentFilter,
    branchFilter,
    debouncedQ,
    activeQueue,
    limit,
    offset,
    queueAutoPicked,
    focusReviewId,
    showToast,
  ]);

  useEffect(() => {
    const cancel = fetchReviews();
    return () => cancel?.();
  }, [fetchReviews, refreshTrigger]);

  const activeReview = useMemo(() => {
    if (selectedDetailOverride && selectedDetailOverride.review_id === selectedId) {
      const fromList = reviews.find((r) => r.review_id === selectedId);
      return fromList || selectedDetailOverride;
    }
    return reviews.find((r) => r.review_id === selectedId) || reviews[0] || null;
  }, [reviews, selectedId, selectedDetailOverride]);

  // Sync editor & case fields whenever activeReview changes
  useEffect(() => {
    if (!activeReview) {
      setEditorText('');
      setInternalNote('');
      setResolutionOutcome('');
      setShowHistory(false);
      setHistoryList([]);
      return;
    }
    setEditorText(activeReview.latest_reply?.reply_text || '');
    setInternalNote(activeReview.assignment?.internal_note || '');
    setResolutionOutcome(activeReview.assignment?.resolution_outcome || '');
    setShowHistory(false);
    setHistoryList([]);
  }, [
    activeReview?.review_id,
    activeReview?.latest_reply?.reply_id,
    activeReview?.latest_reply?.reply_text,
    activeReview?.assignment?.internal_note,
    activeReview?.assignment?.resolution_outcome,
  ]);

  const activeAssignment = activeReview?.assignment || null;
  const isLockedByOther = Boolean(
    activeAssignment?.assigned_to_user_id &&
      currentUser?.id &&
      Number(activeAssignment.assigned_to_user_id) !== Number(currentUser.id) &&
      activeAssignment.status !== 'DONE'
  );
  const requiresOwnerApproval = Boolean(activeAssignment?.require_owner_approval);
  const activeDraft = activeReview?.latest_reply || null;
  const isSent = activeDraft?.status === 'SENT';
  const isPendingApproval = activeDraft?.status === 'PENDING_APPROVAL';
  const liveWarnings = useMemo(
    () => evaluateClientGuardrails(editorText, shopType),
    [editorText, shopType]
  );

  const handleToggleHideComment = async () => {
    if (!activeReview) return;
    try {
      setFbActionBusy(true);
      const nextHidden = !Boolean(activeReview.is_hidden);
      await api.hideFacebookComment(scenarioTag, activeReview.review_id, nextHidden);
      patchLocalReview(activeReview.review_id, (r) => ({ ...r, is_hidden: nextHidden }));
      showToast?.(nextHidden ? 'Đã ẩn bình luận trên Facebook.' : 'Đã hiện lại bình luận.', 'success');
    } catch (err) {
      showToast?.(err.message || 'Không thể đổi trạng thái ẩn bình luận.', 'error');
    } finally {
      setFbActionBusy(false);
    }
  };

  const handleSendPrivateReply = async () => {
    if (!activeReview || !privateReplyText.trim()) return;
    try {
      setFbActionBusy(true);
      await api.sendFacebookPrivateReply(scenarioTag, activeReview.review_id, privateReplyText.trim());
      setPrivateReplyOpen(false);
      setPrivateReplyText('');
      showToast?.('Đã gửi tin nhắn Private Reply cho khách hàng.', 'success');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Gửi Private Reply thất bại.', 'error');
    } finally {
      setFbActionBusy(false);
    }
  };

  const patchLocalReview = (reviewId, updater) => {
    setReviews((prev) => prev.map((r) => (r.review_id === reviewId ? updater(r) : r)));
    setSelectedDetailOverride((prev) =>
      prev && prev.review_id === reviewId ? updater(prev) : prev
    );
  };

  const handleGenerate = async (mode) => {
    if (!activeReview || isLockedByOther) return;
    try {
      setGeneratingMode(mode);
      const res = await api.createReplyDraft(
        activeReview.review_id,
        scenarioTag,
        mode,
        replyIntent
      );
      setEditorText(res.reply_text || '');
      patchLocalReview(activeReview.review_id, (r) => ({
        ...r,
        reply_status: res.status || 'DRAFT',
        latest_reply: res,
      }));
      showToast?.(`Đã tạo bản nháp cho #${activeReview.review_id}!`, 'success');
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo bản nháp phản hồi', 'error');
    } finally {
      setGeneratingMode(null);
    }
  };

  const handleCopy = async (text) => {
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      }
      setCopiedId(activeReview?.review_id || 'copied');
      showToast?.('Đã sao chép câu trả lời vào bộ nhớ tạm!', 'info');
      setTimeout(() => setCopiedId(null), 1800);
    } catch {
      showToast?.('Không thể sao chép vào bộ nhớ tạm', 'error');
    }
  };

  const handleSubmitReply = async (targetStatus) => {
    if (!activeReview || isLockedByOther) return;
    const cleanText = editorText.trim();
    if (!cleanText) {
      showToast?.('Vui lòng nhập hoặc tạo nội dung câu trả lời trước.', 'error');
      return;
    }
    try {
      setSubmittingAction(true);
      let replyId = activeDraft?.reply_id;
      if (!replyId) {
        const created = await api.createReplyDraft(
          activeReview.review_id,
          scenarioTag,
          'template',
          replyIntent
        );
        replyId = created.reply_id;
      }
      if (targetStatus === 'SENT') {
        await handleCopy(cleanText);
      }
      await api.updateReplyStatus(replyId, targetStatus, cleanText);
      showToast?.(
        targetStatus === 'PENDING_APPROVAL'
          ? `Đã chuyển ca #${activeReview.review_id} lên Owner duyệt!`
          : `Đã sao chép & đánh dấu đã gửi ca #${activeReview.review_id}!`,
        'success'
      );
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Không thể cập nhật trạng thái phản hồi', 'error');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleSaveCaseNote = async () => {
    if (!activeReview || isLockedByOther) return;
    try {
      setSavingCase(true);
      const res = await api.updateReviewCase(activeReview.review_id, {
        scenario_tag: scenarioTag,
        internal_note: internalNote,
        resolution_outcome: resolutionOutcome,
      });
      if (res?.assignment) {
        patchLocalReview(activeReview.review_id, (r) => ({
          ...r,
          assignment: res.assignment,
        }));
      }
      showToast?.(`Đã lưu ghi chú nội bộ cho #${activeReview.review_id}!`, 'success');
    } catch (err) {
      showToast?.(err.message || 'Không thể lưu ghi chú ca xử lý', 'error');
    } finally {
      setSavingCase(false);
    }
  };

  const handleToggleHistory = async () => {
    if (!activeReview) return;
    if (showHistory) {
      setShowHistory(false);
      return;
    }
    try {
      const res = await api.getReviewReplies(activeReview.review_id, scenarioTag);
      setHistoryList(res?.replies || []);
      setShowHistory(true);
    } catch (err) {
      showToast?.(err.message || 'Không thể tải lịch sử nháp', 'error');
    }
  };

  const handleSyncMarketplace = async () => {
    try {
      setSyncingMarket(true);
      const res = await api.getShopConnectors(scenarioTag);
      const active = res?.connections || [];
      if (active.length === 0) {
        showToast?.('Shop chưa cấu hình kết nối kênh tự động.', 'info');
        return;
      }
      await Promise.all(active.map((c) => api.syncShopConnector(scenarioTag, c.platform, {})));
      showToast?.(`Đã đồng bộ phản hồi mới từ ${active.length} kênh!`, 'success');
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Đồng bộ đánh giá thất bại', 'error');
    } finally {
      setSyncingMarket(false);
    }
  };

  const handleRunAutoReply5Star = async () => {
    try {
      setBulkBusy(true);
      const res = await api.triggerAutoReply5Star({
        scenario_tag: scenarioTag,
        limit: 50,
        push_to_marketplace: true,
      });
      setAutoReplyConfirmOpen(false);
      showToast?.(
        `Đã tự động trả lời ${res.replied_count || 0} đánh giá 5★ sạch (bỏ qua ${
          res.skipped_count || 0
        } bài)!`,
        'success'
      );
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Auto-reply 5★ thất bại', 'error');
    } finally {
      setBulkBusy(false);
    }
  };

  const isEligibleForBulk = (rev) => {
    const ratingOk = rev.rating !== null && rev.rating !== undefined && Number(rev.rating) >= 4;
    const noHidden = !(rev.anomaly_flags || []).includes('HIDDEN_COMPLAINT');
    const a = rev.assignment;
    const lockedOther = Boolean(
      a?.assigned_to_user_id &&
        currentUser?.id &&
        Number(a.assigned_to_user_id) !== Number(currentUser.id) &&
        a.status !== 'DONE'
    );
    const reqApp = Boolean(a?.require_owner_approval);
    return ratingOk && noHidden && !lockedOther && !reqApp && rev.reply_status !== 'SENT';
  };

  const handleToggleBulk = (revId) => {
    setSelectedBulkIds((prev) => {
      const next = new Set(prev);
      if (next.has(revId)) next.delete(revId);
      else next.add(revId);
      return next;
    });
  };

  const handleBulkSendClean = async () => {
    const ids = Array.from(selectedBulkIds).slice(0, 50);
    if (ids.length === 0) return;
    try {
      setBulkBusy(true);
      const draftRes = await api.bulkCreateReplyDrafts({
        scenario_tag: scenarioTag,
        review_ids: ids,
        mode: 'template',
      });
      const replyIds = (draftRes?.drafts || []).map((d) => d.reply_id).filter(Boolean);
      if (replyIds.length === 0) {
        showToast?.('Không có bản nháp hợp lệ để gửi hàng loạt.', 'info');
        return;
      }
      const sendRes = await api.bulkUpdateReplyStatus({
        scenario_tag: scenarioTag,
        reply_ids: replyIds,
        status: 'SENT',
        push_to_marketplace: true,
        safe_only: true,
      });
      showToast?.(
        `Đã soạn & gửi ${sendRes.updated_count || 0} phản hồi tích cực!`,
        'success'
      );
      setSelectedBulkIds(new Set());
      fetchReviews();
    } catch (err) {
      showToast?.(err.message || 'Không thể gửi hàng loạt', 'error');
    } finally {
      setBulkBusy(false);
    }
  };

  const queueTabs = [
    {
      id: 'assigned_to_me',
      label: 'Owner giao cho tôi',
      count: queueSummary?.assigned_to_me_count ?? 0,
      highlight: true,
    },
    {
      id: 'urgent',
      label: 'Cần xử lý gấp',
      count: queueSummary?.urgent_count ?? 0,
    },
    {
      id: 'unreplied',
      label: 'Chưa trả lời',
      count: queueSummary?.unreplied_count ?? 0,
    },
    {
      id: 'pending_approval',
      label: 'Chờ Owner duyệt',
      count: queueSummary?.pending_approval_count ?? 0,
    },
    {
      id: 'done',
      label: 'Đã gửi',
      count: queueSummary?.sent_count ?? 0,
    },
    {
      id: '',
      label: 'Tất cả',
      count: queueSummary?.total_reviews ?? 0,
    },
  ];

  const currentPage = Math.floor(offset / limit) + 1;

  return (
    <div className="space-y-4">
      {shopType === 'facebook' && (
        <div className="flex items-center gap-2 p-1 rounded-xl bg-slate-100 dark:bg-slate-800/80 w-fit">
          <button
            type="button"
            onClick={() => setCskhSubTab('comments')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition ${
              cskhSubTab === 'comments'
                ? 'bg-white dark:bg-slate-900 text-blue-600 dark:text-blue-400 shadow-sm'
                : 'text-slate-600 dark:text-slate-300'
            }`}
          >
            Bình luận & Đánh giá Fanpage
          </button>
          <button
            type="button"
            onClick={() => setCskhSubTab('messenger')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition inline-flex items-center gap-1.5 ${
              cskhSubTab === 'messenger'
                ? 'bg-white dark:bg-slate-900 text-blue-600 dark:text-blue-400 shadow-sm'
                : 'text-slate-600 dark:text-slate-300'
            }`}
          >
            <MessageCircle className="w-3.5 h-3.5" />
            <span>Hộp thư Messenger 2 chiều</span>
          </button>
        </div>
      )}

      {shopType === 'facebook' && cskhSubTab === 'messenger' ? (
        <FacebookMessengerPanel
          scenarioTag={scenarioTag}
          userRole="cskh"
          showToast={showToast}
        />
      ) : (
        <>
          {/* Channel Filter Pills + Top Queue Strip + Quick Actions */}
          {shopType === 'facebook' && (
            <div className="flex items-center gap-1.5 flex-wrap">
              {[
                { id: '', label: 'Tất cả loại tương tác' },
                { id: 'lead', label: 'Hỏi mua (Lead)' },
                { id: 'complaint', label: 'Khiếu nại' },
                { id: 'review', label: 'Đánh giá sao' },
                { id: 'spam', label: 'Spam' },
              ].map((it) => (
                <button
                  key={it.id || 'all_intent'}
                  type="button"
                  onClick={() => {
                    setIntentFilter(it.id);
                    setOffset(0);
                  }}
                  className={`px-2.5 py-1 rounded-lg text-xs font-semibold border ${
                    intentFilter === it.id
                      ? 'bg-blue-600 text-white border-blue-600'
                      : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700'
                  }`}
                >
                  {it.label}
                </button>
              ))}
            </div>
          )}

          {shopType === 'offline_store' && branches.length > 0 && (
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                Lọc theo chi nhánh:
              </span>
              <select
                value={branchFilter}
                onChange={(e) => {
                  setBranchFilter(e.target.value);
                  setOffset(0);
                }}
                className="h-8 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
              >
                <option value="">Tất cả chi nhánh ({branches.length})</option>
                {branches.map((b) => (
                  <option key={b.id} value={b.name}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>
          )}

      {/* Top Queue Strip + Quick Actions */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-1.5 flex-wrap">
          {queueTabs.map((tab) => {
            const active = activeQueue === tab.id;
            return (
              <button
                key={tab.id || 'all'}
                type="button"
                onClick={() => {
                  setActiveQueue(tab.id);
                  setOffset(0);
                }}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                  active
                    ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
                    : tab.highlight && tab.count > 0
                    ? 'bg-amber-50 dark:bg-amber-950/40 text-amber-800 dark:text-amber-300 border-amber-300 dark:border-amber-700 hover:bg-amber-100'
                    : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-800 hover:border-slate-300'
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[11px] tabular-nums ${
                    active
                      ? 'bg-white/20 text-white'
                      : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300'
                  }`}
                >
                  {tab.count}
                </span>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <Button
            variant="secondary"
            size="sm"
            onClick={() =>
              api
                .exportShopReplies(scenarioTag, shopType === 'offline_store' ? 'xlsx' : 'csv')
                .catch((err) => showToast?.(err.message, 'error'))
            }
          >
            <Download className="w-3.5 h-3.5" />
            <span>{shopType === 'offline_store' ? 'Xuất Excel CSKH' : 'Xuất phản hồi CSV'}</span>
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={bulkBusy}
            onClick={() => setAutoReplyConfirmOpen(true)}
          >
            <Sparkles className="w-3.5 h-3.5 text-amber-500" />
            <span>Auto-reply 5★ sạch</span>
          </Button>
          {typeMeta.supportsOAuthSync && (
            <Button
              variant="secondary"
              size="sm"
              disabled={syncingMarket}
              onClick={handleSyncMarketplace}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${syncingMarket ? 'animate-spin' : ''}`} />
              <span>{syncingMarket ? 'Đang đồng bộ...' : 'Đồng bộ kênh'}</span>
            </Button>
          )}
        </div>
      </div>

      {/* Split-View Inbox Container */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* LEFT PANE: Compact Priority Queue (38% -> 5/12 cols) */}
        <Card className="lg:col-span-5 space-y-3" padding="p-3.5">
          {/* Search + Filter Toggle */}
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchText}
                onChange={(e) => {
                  setSearchText(e.target.value);
                  setOffset(0);
                }}
                placeholder="Tìm nội dung, mã đơn, phân loại..."
                className="w-full h-9 pl-9 pr-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
              />
            </div>
            <Button
              variant={showFilters ? 'primary' : 'secondary'}
              size="sm"
              onClick={() => setShowFilters((v) => !v)}
              title="Bộ lọc nâng cao"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              <span>Lọc</span>
            </Button>
          </div>

          {showFilters && (
            <div className="grid grid-cols-2 gap-2 p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-xs">
              <select
                value={ratingFilter}
                onChange={(e) => {
                  setRatingFilter(e.target.value);
                  setOffset(0);
                }}
                className="h-8 px-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
              >
                <option value="">Mọi số sao</option>
                <option value="low">1–2★ / Tiêu cực (Gấp)</option>
                <option value="unrated">Không kèm số sao</option>
                <option value="3">3★</option>
                <option value="4">4★</option>
                <option value="5">5★</option>
              </select>
              <select
                value={aspect}
                onChange={(e) => {
                  setAspect(e.target.value);
                  setOffset(0);
                }}
                className="h-8 px-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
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
                value={polarity}
                onChange={(e) => {
                  setPolarity(e.target.value);
                  setOffset(0);
                }}
                className="h-8 px-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
              >
                <option value="">Mọi cảm xúc</option>
                <option value="negative">Phàn nàn</option>
                <option value="positive">Khen ngợi</option>
              </select>
              <label className="inline-flex items-center gap-1.5 px-1 cursor-pointer">
                <input
                  type="checkbox"
                  checked={anomalyOnly}
                  onChange={(e) => {
                    setAnomalyOnly(e.target.checked);
                    setOffset(0);
                  }}
                />
                <span>Chê ẩn / Spam</span>
              </label>
            </div>
          )}

          {/* Safe Bulk Bar (Positive 4-5 star only) */}
          {selectedBulkIds.size > 0 && (
            <div className="p-2.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-indigo-700 dark:text-indigo-300">
                Đã chọn {selectedBulkIds.size} ca tích cực
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setSelectedBulkIds(new Set())}
                >
                  Bỏ chọn
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={bulkBusy}
                  onClick={handleBulkSendClean}
                >
                  {bulkBusy && <Loader2 className="w-3 h-3 animate-spin" />}
                  <span>Soạn &amp; Gửi nhanh</span>
                </Button>
              </div>
            </div>
          )}

          {/* Queue Items List */}
          {loading ? (
            <LoadingState compact title="Đang tải hàng đợi CSKH..." />
          ) : loadError && reviews.length === 0 ? (
            <BackendErrorState message={loadError} onRetry={fetchReviews} />
          ) : reviews.length === 0 ? (
            <EmptyState
              icon={Search}
              title="Hàng đợi trống"
              description="Không có đánh giá nào khớp bộ lọc hiện tại."
            />
          ) : (
            <div className="space-y-2 max-h-[68vh] overflow-y-auto pr-1">
              {reviews.map((rev) => {
                const isSelected = activeReview?.review_id === rev.review_id;
                const a = rev.assignment;
                const mine = Boolean(
                  a?.assigned_to_user_id &&
                    currentUser?.id &&
                    Number(a.assigned_to_user_id) === Number(currentUser.id) &&
                    a.status !== 'DONE'
                );
                const otherOwner = Boolean(
                  a?.assigned_to_user_id &&
                    currentUser?.id &&
                    Number(a.assigned_to_user_id) !== Number(currentUser.id) &&
                    a.status !== 'DONE'
                );
                const canBulk = isEligibleForBulk(rev);

                return (
                  <div
                    key={rev.review_id}
                    onClick={() => setSelectedId(rev.review_id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') setSelectedId(rev.review_id);
                    }}
                    className={`p-3 rounded-xl border cursor-pointer transition space-y-1.5 ${
                      isSelected
                        ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-950/40 ring-1 ring-indigo-500/30'
                        : 'border-slate-200/80 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 bg-white dark:bg-slate-900'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {canBulk && (
                          <input
                            type="checkbox"
                            aria-label={`Chọn hàng loạt ${rev.review_id}`}
                            checked={selectedBulkIds.has(rev.review_id)}
                            onClick={(e) => e.stopPropagation()}
                            onChange={() => handleToggleBulk(rev.review_id)}
                            className="rounded border-slate-300 text-indigo-600"
                          />
                        )}
                        <span className="font-mono text-[11px] font-bold text-slate-800 dark:text-slate-200">
                          #{rev.review_id}
                        </span>
                        <span className={getChannelMeta(rev.platform).badgeClass}>
                          {getChannelMeta(rev.platform).shortLabel}
                        </span>
                        {rev.rating !== null && rev.rating !== undefined ? (
                          <span className="inline-flex items-center gap-0.5 text-amber-500 text-xs font-bold">
                            {rev.rating}
                            <Star className="w-3 h-3 fill-amber-400" />
                          </span>
                        ) : (
                          <span className="text-[11px] font-medium px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500">
                            Không sao
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-1 flex-wrap">
                        {mine && a?.status === 'NEEDS_REVISION' && (
                          <Badge tone="danger">Cần sửa lại</Badge>
                        )}
                        {mine && a?.priority === 'URGENT' && (
                          <Badge tone="danger">Khẩn</Badge>
                        )}
                        {mine && a?.status !== 'NEEDS_REVISION' && (
                          <Badge tone="warning">Owner giao</Badge>
                        )}
                        {otherOwner && (
                          <Badge tone="neutral">
                            <Lock className="w-2.5 h-2.5" /> {a.assigned_to_name}
                          </Badge>
                        )}
                        {rev.sla_overdue && !mine && (
                          <Badge tone="danger">SLA &gt;24h</Badge>
                        )}
                        {rev.reply_status === 'SENT' && <Badge tone="success">Đã gửi</Badge>}
                        {rev.reply_status === 'PENDING_APPROVAL' && (
                          <Badge tone="warning">Chờ duyệt</Badge>
                        )}
                      </div>
                    </div>

                    <p className="text-xs text-slate-700 dark:text-slate-300 line-clamp-2 leading-relaxed">
                      “{rev.text_raw}”
                    </p>
                  </div>
                );
              })}
            </div>
          )}

          {/* Compact Pagination */}
          {totalCount > limit && (
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 dark:border-slate-800 text-[11px] text-slate-500">
              <span>
                Trang {currentPage}/{Math.max(1, Math.ceil(totalCount / limit))} ({totalCount})
              </span>
              <div className="flex items-center gap-1">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset((p) => Math.max(0, p - limit))}
                >
                  <ChevronLeft className="w-3.5 h-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={offset + limit >= totalCount}
                  onClick={() => setOffset((p) => p + limit)}
                >
                  <ChevronRight className="w-3.5 h-3.5" />
                </Button>
              </div>
            </div>
          )}
        </Card>

        {/* RIGHT PANE: Focused Case Workspace (62% -> 7/12 cols) */}
        <div className="lg:col-span-7 space-y-4">
          {!activeReview ? (
            <Card>
              <EmptyState
                icon={FileText}
                title="Chọn một đánh giá ở cột bên trái để bắt đầu xử lý"
                description="Các ca do Owner giao kèm ghi chú chỉ đạo được ưu tiên hiển thị đầu tiên."
              />
            </Card>
          ) : (
            <Card className="space-y-4">
              {/* Owner Note / Revision / Soft-Lock Banners */}
              {isLockedByOther && (
                <div className="p-3 rounded-xl bg-slate-100 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 flex items-center gap-2.5 text-xs text-slate-700 dark:text-slate-200">
                  <Lock className="w-4 h-4 text-slate-500 shrink-0" />
                  <span>
                    Ca này đang được Owner giao cho{' '}
                    <strong>{activeAssignment?.assigned_to_name}</strong> xử lý. Bạn chỉ có quyền
                    xem để tránh trùng lặp phản hồi.
                  </span>
                </div>
              )}

              {activeAssignment?.status === 'NEEDS_REVISION' && activeAssignment?.owner_feedback && (
                <div className="p-3.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 space-y-1 text-xs">
                  <div className="font-bold text-rose-700 dark:text-rose-300 flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4" />
                    <span>Owner yêu cầu chỉnh sửa lại câu trả lời:</span>
                  </div>
                  <p className="text-rose-800 dark:text-rose-200">
                    {activeAssignment.owner_feedback}
                  </p>
                </div>
              )}

              {activeAssignment?.assigned_to_user_id && (
                <div className="p-3.5 rounded-xl bg-amber-50/70 dark:bg-amber-950/30 border border-amber-200/90 dark:border-amber-800/70 space-y-1 text-xs">
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <span className="font-bold text-amber-900 dark:text-amber-200">
                      Chỉ đạo từ Owner ({activeAssignment.assigned_by_email || 'Chủ shop'})
                    </span>
                    <div className="flex items-center gap-1.5">
                      {activeAssignment.priority === 'URGENT' && (
                        <Badge tone="danger">Khẩn cấp</Badge>
                      )}
                      {requiresOwnerApproval && (
                        <Badge tone="warning">Cần Owner duyệt trước khi gửi</Badge>
                      )}
                    </div>
                  </div>
                  <p className="text-amber-900/90 dark:text-amber-100 leading-relaxed">
                    {activeAssignment.owner_note || 'Vui lòng kiểm tra kỹ và phản hồi chuẩn G1–G6.'}
                  </p>
                </div>
              )}

              {/* Full Review Context */}
              <div className="space-y-2.5 pb-3 border-b border-slate-100 dark:border-slate-800">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-xs font-bold px-2.5 py-0.5 rounded-lg bg-slate-100 dark:bg-slate-800">
                      #{activeReview.review_id}
                    </span>
                    <span className={getChannelMeta(activeReview.platform).badgeClass}>
                      {getChannelMeta(activeReview.platform).label}
                    </span>
                    {activeReview.variation && (
                      <Badge tone="neutral">{activeReview.variation}</Badge>
                    )}
                    {activeReview.intent_type && activeReview.intent_type !== 'review' && (
                      <Badge tone={activeReview.intent_type === 'lead' ? 'info' : activeReview.intent_type === 'complaint' ? 'danger' : 'neutral'}>
                        {activeReview.intent_type === 'lead'
                          ? 'Hỏi mua (Lead)'
                          : activeReview.intent_type === 'complaint'
                          ? 'Khiếu nại'
                          : 'Spam'}
                      </Badge>
                    )}
                    {activeReview.branch_name && (
                      <Badge tone="success">{activeReview.branch_name}</Badge>
                    )}
                    {activeReview.is_hidden && <Badge tone="warning">Đã ẩn bình luận</Badge>}
                    {activeReview.rating !== null && activeReview.rating !== undefined ? (
                      <div className="flex items-center gap-0.5 text-amber-400">
                        {Array.from({ length: activeReview.rating }).map((_, i) => (
                          <Star key={i} className="w-3.5 h-3.5 fill-amber-400" />
                        ))}
                      </div>
                    ) : (
                      <Badge tone="neutral">Không sao</Badge>
                    )}
                    {activeReview.sla_overdue && <Badge tone="danger">Quá hạn SLA 24h</Badge>}
                  </div>
                  {activeReview.created_at && (
                    <span className="text-xs text-slate-400 tabular-nums">
                      {activeReview.created_at.slice(0, 10)}
                    </span>
                  )}
                </div>

                <p className="text-sm text-slate-900 dark:text-white leading-relaxed">
                  “{activeReview.text_raw}”
                </p>

                {activeReview.customer_contact && (
                  <div className="flex items-center gap-2 text-xs p-2 rounded-lg bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-200/80 dark:border-emerald-800/60">
                    <PhoneCall className="w-3.5 h-3.5 text-emerald-600" />
                    <span className="font-semibold text-emerald-800 dark:text-emerald-300">
                      Liên hệ khách hàng: {activeReview.customer_contact}
                    </span>
                    <button
                      type="button"
                      onClick={() => handleCopy(activeReview.customer_contact)}
                      className="ml-auto text-[11px] font-semibold text-emerald-700 hover:underline"
                    >
                      Copy SĐT/Zalo
                    </button>
                  </div>
                )}

                {shopType === 'facebook' && (
                  <div className="space-y-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={fbActionBusy}
                        onClick={() => {
                          setPrivateReplyOpen((v) => !v);
                          if (!privateReplyText && editorText) setPrivateReplyText(editorText);
                        }}
                      >
                        <MessageCircle className="w-3.5 h-3.5 text-blue-600" />
                        <span>Nhắn Private Reply</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={fbActionBusy}
                        onClick={handleToggleHideComment}
                      >
                        {activeReview.is_hidden ? (
                          <Eye className="w-3.5 h-3.5" />
                        ) : (
                          <EyeOff className="w-3.5 h-3.5 text-amber-600" />
                        )}
                        <span>{activeReview.is_hidden ? 'Hiện lại bình luận' : 'Ẩn bình luận'}</span>
                      </Button>
                    </div>
                    {privateReplyOpen && (
                      <div className="p-2.5 rounded-xl border border-blue-200 dark:border-blue-800 bg-blue-50/50 dark:bg-blue-950/20 space-y-2">
                        <textarea
                          rows={2}
                          value={privateReplyText}
                          onChange={(e) => setPrivateReplyText(e.target.value)}
                          placeholder="Nhập tin nhắn riêng gửi thẳng vào Messenger của người bình luận..."
                          className="w-full p-2 rounded-lg border border-blue-200 dark:border-blue-700 bg-white dark:bg-slate-900 text-xs"
                        />
                        <div className="flex justify-end gap-2">
                          <Button size="sm" variant="secondary" onClick={() => setPrivateReplyOpen(false)}>
                            Đóng
                          </Button>
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={fbActionBusy || !privateReplyText.trim()}
                            onClick={handleSendPrivateReply}
                          >
                            Gửi Private Reply
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {activeReview.opinions && activeReview.opinions.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {activeReview.opinions.map((op, i) => (
                      <Badge
                        key={i}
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
              </div>

              {/* Composer Controls: Intent + AI/Template + Macros */}
              <div className="space-y-3">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className="text-[11px] font-semibold text-slate-500 mr-1">
                      Hướng xử lý:
                    </span>
                    {REPLY_INTENTS.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        disabled={isLockedByOther || isSent || isPendingApproval}
                        onClick={() => setReplyIntent(item.id)}
                        className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                          replyIntent === item.id
                            ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300'
                            : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                        }`}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>

                  <div className="flex items-center gap-2 flex-wrap">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={isLockedByOther || isSent || isPendingApproval || Boolean(generatingMode)}
                      onClick={() => handleGenerate('template')}
                    >
                      {generatingMode === 'template' ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Bot className="w-3.5 h-3.5 text-indigo-600" />
                      )}
                      <span>Tạo mẫu sát ý</span>
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={isLockedByOther || isSent || isPendingApproval || Boolean(generatingMode)}
                      onClick={() => handleGenerate('llm')}
                    >
                      {generatingMode === 'llm' ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="w-3.5 h-3.5" />
                      )}
                      <span>AI viết trả lời</span>
                    </Button>
                  </div>
                </div>

                {/* Saved Shop Reply Templates */}
                <ReplyTemplatesBar
                  scenarioTag={scenarioTag}
                  onInsertTemplate={(txt) => setEditorText(txt)}
                  showToast={showToast}
                />

                {/* Quick Macros */}
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[11px] text-slate-400">Chèn mẫu nhanh:</span>
                  {QUICK_MACROS.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      disabled={isLockedByOther || isSent || isPendingApproval}
                      onClick={() => setEditorText(m.text)}
                      className="text-[11px] px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-indigo-50 hover:text-indigo-700 dark:hover:bg-indigo-950/50 transition disabled:opacity-40"
                    >
                      + {m.label}
                    </button>
                  ))}
                </div>

                {/* Inline Editor */}
                <div className="relative">
                  <textarea
                    rows={4}
                    disabled={isLockedByOther || isSent || isPendingApproval}
                    value={editorText}
                    onChange={(e) => setEditorText(e.target.value)}
                    placeholder={
                      shopType === 'offline_store'
                        ? 'Soạn kịch bản lời thoại gọi điện / nhắn Zalo CSKH cho chi nhánh (hoặc bấm AI viết trả lời)...'
                        : shopType === 'website'
                        ? 'Soạn phản hồi đẩy về Website (được phép kèm link hướng dẫn/bảo hành chính thức)...'
                        : "Bấm 'AI viết trả lời', 'Tạo mẫu sát ý' hoặc tự soạn nội dung phản hồi chuẩn G1–G6..."
                    }
                    className="w-full text-sm leading-relaxed p-3.5 pr-10 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-slate-50 dark:disabled:bg-slate-800/60"
                  />
                  {editorText && (
                    <button
                      type="button"
                      onClick={() => handleCopy(editorText)}
                      title="Sao chép nhanh"
                      className="absolute top-3 right-3 p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      {copiedId === activeReview.review_id ? (
                        <Check className="w-4 h-4 text-emerald-600" />
                      ) : (
                        <Copy className="w-4 h-4" />
                      )}
                    </button>
                  )}
                </div>

                {/* Live G1-G6 Status Bar */}
                <div className="flex items-center justify-between flex-wrap gap-2 text-xs">
                  <div className="flex items-center gap-2 flex-wrap">
                    {liveWarnings.length === 0 ? (
                      <Badge tone="success">
                        <ShieldCheck className="w-3 h-3" /> Sẵn sàng gửi (Đạt G1–G6)
                      </Badge>
                    ) : (
                      <Badge tone="danger">
                        <ShieldAlert className="w-3 h-3" /> {liveWarnings[0]}
                      </Badge>
                    )}
                    {isSent && <Badge tone="success">Đã gửi khách</Badge>}
                    {isPendingApproval && (
                      <Badge tone="warning">Đang chờ Owner phê duyệt</Badge>
                    )}
                    {activeDraft?.external_sync_status === 'FAILED' && (
                      <Badge tone="danger">Đẩy sàn lỗi</Badge>
                    )}
                  </div>
                  <span className="text-[11px] text-slate-400 tabular-nums">
                    {editorText.trim().length}/600 ký tự
                  </span>
                </div>

                {/* Primary Footer Actions (Max 2 Action Buttons) */}
                <div className="flex items-center justify-between flex-wrap gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                  <Button variant="ghost" size="sm" onClick={handleToggleHistory}>
                    <History className="w-3.5 h-3.5" />
                    <span>{showHistory ? 'Ẩn lịch sử nháp' : 'Lịch sử nháp'}</span>
                  </Button>

                  {!isLockedByOther && !isSent && !isPendingApproval && (
                    <div className="flex items-center gap-2 flex-wrap">
                      {!requiresOwnerApproval && (
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={submittingAction || !editorText.trim()}
                          onClick={() => handleSubmitReply('PENDING_APPROVAL')}
                        >
                          <ShieldAlert className="w-3.5 h-3.5 text-amber-500" />
                          <span>Chuyển Owner duyệt</span>
                        </Button>
                      )}
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={
                          submittingAction ||
                          !editorText.trim() ||
                          liveWarnings.length > 0
                        }
                        onClick={() =>
                          handleSubmitReply(requiresOwnerApproval ? 'PENDING_APPROVAL' : 'SENT')
                        }
                      >
                        {submittingAction ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Send className="w-3.5 h-3.5" />
                        )}
                        <span>
                          {requiresOwnerApproval
                            ? 'Gửi Owner duyệt trước khi gửi'
                            : 'Sao chép & Đánh dấu đã gửi'}
                        </span>
                      </Button>
                    </div>
                  )}
                </div>

                {showHistory && (
                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-700 space-y-1.5 max-h-40 overflow-y-auto">
                    {historyList.length === 0 ? (
                      <div className="text-xs text-slate-400">Chưa có phiên bản nháp nào.</div>
                    ) : (
                      historyList.map((h) => (
                        <div key={h.id} className="text-xs space-y-0.5 pb-1.5 border-b border-slate-200/60 dark:border-slate-700/60 last:border-0">
                          <div className="text-[11px] text-slate-400">
                            #{h.id} • {h.status} • {h.mode_used} •{' '}
                            {String(h.created_at || '').slice(0, 16).replace('T', ' ')}
                          </div>
                          <p className="text-slate-700 dark:text-slate-200">{h.reply_text}</p>
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>

              {/* Internal Note & Resolution Outcome */}
              <div className="pt-3 border-t border-slate-100 dark:border-slate-800 space-y-2.5">
                <div className="text-xs font-semibold text-slate-700 dark:text-slate-200 flex items-center gap-1.5">
                  <BookmarkCheck className="w-4 h-4 text-indigo-500" />
                  <span>Ghi chú nội bộ &amp; Kết quả xử lý ca</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <input
                    type="text"
                    disabled={isLockedByOther}
                    value={internalNote}
                    onChange={(e) => setInternalNote(e.target.value)}
                    placeholder="VD: Đã nhắn qua kênh CSKH hẹn kiểm tra & đổi trả..."
                    className="sm:col-span-2 h-9 px-3 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                  />
                  <select
                    disabled={isLockedByOther}
                    value={resolutionOutcome}
                    onChange={(e) => setResolutionOutcome(e.target.value)}
                    className="h-9 px-2.5 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                  >
                    <option value="">-- Kết quả xử lý --</option>
                    {RESOLUTION_OUTCOMES.filter(Boolean).map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex justify-end">
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={isLockedByOther || savingCase}
                    onClick={handleSaveCaseNote}
                  >
                    {savingCase && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                    <span>Lưu ghi chú ca</span>
                  </Button>
                </div>
              </div>
            </Card>
          )}
        </div>
      </div>

      {/* Safe Confirmation Modal for Auto-Reply 5 Star */}
      <Modal
        isOpen={autoReplyConfirmOpen}
        onClose={() => setAutoReplyConfirmOpen(false)}
        icon={Sparkles}
        title="Xác nhận tự động trả lời 5★ sạch"
        subtitle="Hệ thống chỉ tự động phản hồi các đánh giá 5★ không có điểm chê ẩn, không phải spam và chưa được Owner giao riêng."
        maxWidth="max-w-md"
      >
        <div className="space-y-4 text-xs text-slate-600 dark:text-slate-300">
          <p>
            Toàn bộ các đánh giá <strong>1–4★</strong>, đánh giá có{' '}
            <strong>lỗi/chê ẩn</strong> hoặc <strong>ca Owner đã giao</strong> sẽ được bỏ qua
            tuyệt đối an toàn.
          </p>
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
            <Button variant="ghost" size="sm" onClick={() => setAutoReplyConfirmOpen(false)}>
              Hủy
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={bulkBusy}
              onClick={handleRunAutoReply5Star}
            >
              {bulkBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>Xác nhận chạy Auto-reply 5★</span>
            </Button>
          </div>
        </div>
      </Modal>
        </>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
