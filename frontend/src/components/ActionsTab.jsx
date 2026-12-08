import React, { useState } from 'react';
import {
  Sparkles,
  ShieldCheck,
  CheckCircle2,
  Edit3,
  XCircle,
  BarChart3,
  FileSearch,
  Clock,
  Target,
  Zap,
  Megaphone,
  Wrench,
  ChevronDown,
  Loader2,
  Copy,
  FileText,
} from 'lucide-react';
import { api } from '../api/client';
import {
  ACTION_TYPE_META,
  STATUS_META,
  EFFORT_LABELS,
  IMPACT_LABELS,
  CRITIC_RULES_SUMMARY,
  getShopTypeMeta,
} from '../constants/taxonomy';
import {
  Card,
  SectionHeader,
  Button,
  Badge,
  Segmented,
  EmptyState,
  Collapsible,
  InfoTip,
  LoadingState,
  BackendErrorState,
} from './ui';
import DecisionModal from './DecisionModal';

export default function ActionsTab({
  scenarioTag,
  shopInfo = null,
  actions = [],
  loading = false,
  loadError = null,
  onRetry,
  userRole = 'owner',
  includeArchived = false,
  onToggleIncludeArchived,
  onRefreshActions,
  onOpenEvidence,
  showToast,
}) {
  const [categoryFilter, setCategoryFilter] = useState('ALL'); // ALL, MARKETING, OPS
  const [statusFilter, setStatusFilter] = useState('ALL'); // ALL, PENDING, APPROVED, EDITED, REJECTED
  const [generating, setGenerating] = useState(false);
  const [lastTrace, setLastTrace] = useState(null);
  const [expandedIds, setExpandedIds] = useState(() => new Set());

  // Decision Modal state
  const [decisionModal, setDecisionModal] = useState({
    isOpen: false,
    actionItem: null,
    mode: 'EDITED',
  });
  const [submittingDecision, setSubmittingDecision] = useState(false);

  // Impact measurement state per action
  const [impactMap, setImpactMap] = useState({});
  const [loadingImpactId, setLoadingImpactId] = useState(null);
  const [sinceDateMap, setSinceDateMap] = useState({});

  const shopType = String(shopInfo?.shop_type || shopInfo?.platforms?.[0] || 'shopee').toLowerCase();
  const typeMeta = getShopTypeMeta(shopType);

  // Stage 3: Marketing Asset Generator state per action
  const [assetsOpenIds, setAssetsOpenIds] = useState(() => new Set());
  const [assetsMap, setAssetsMap] = useState({});
  const [loadingAssetsId, setLoadingAssetsId] = useState(null);
  const [generatingAssetsId, setGeneratingAssetsId] = useState(null);

  const ASSET_LABELS = {
    social_post: 'Bài đăng MXH',
    short_video_script: 'Kịch bản Video 30s',
    listing_faq: 'Mô tả / FAQ',
    winback_message: 'Tin nhắn CSKH',
  };

  const toggleAssetPanel = async (actionId) => {
    const willOpen = !assetsOpenIds.has(actionId);
    setAssetsOpenIds((prev) => {
      const next = new Set(prev);
      if (next.has(actionId)) next.delete(actionId);
      else next.add(actionId);
      return next;
    });
    if (willOpen && !assetsMap[actionId]) {
      try {
        setLoadingAssetsId(actionId);
        const res = await api.getActionAssets(actionId, scenarioTag);
        setAssetsMap((prev) => ({ ...prev, [actionId]: res?.assets || [] }));
      } catch (err) {
        showToast?.(err.message || 'Không tải được nội dung Marketing đã tạo', 'error');
      } finally {
        setLoadingAssetsId(null);
      }
    }
  };

  const handleGenerateAssets = async (actionId) => {
    try {
      setGeneratingAssetsId(actionId);
      const res = await api.generateActionAssets(actionId, {
        scenario_tag: scenarioTag,
        asset_types: Object.keys(ASSET_LABELS),
        channel: shopType,
      });
      setAssetsMap((prev) => ({ ...prev, [actionId]: res?.assets || [] }));
      showToast?.(`Đã tạo ${res?.assets?.length || 0} nội dung Marketing sẵn dùng!`, 'success');
    } catch (err) {
      showToast?.(err.message || 'Tạo nội dung Marketing thất bại', 'error');
    } finally {
      setGeneratingAssetsId(null);
    }
  };

  const handleUpdateAssetStatus = async (actionId, assetId, status) => {
    try {
      const updated = await api.updateMarketingAsset(assetId, {
        scenario_tag: scenarioTag,
        status,
      });
      setAssetsMap((prev) => ({
        ...prev,
        [actionId]: (prev[actionId] || []).map((a) => (a.id === assetId ? updated : a)),
      }));
      showToast?.(`Đã cập nhật trạng thái nội dung sang ${status}.`, 'success');
    } catch (err) {
      showToast?.(err.message || 'Không thể cập nhật trạng thái nội dung', 'error');
    }
  };

  React.useEffect(() => {
    setLastTrace(null);
    setImpactMap({});
  }, [scenarioTag]);

  const getActionSinceDate = (act) =>
    sinceDateMap[act.id] ??
    (act.implemented_at
      ? String(act.implemented_at).slice(0, 10)
      : act.created_at
      ? String(act.created_at).slice(0, 10)
      : new Date(Date.now() - 14 * 86400000).toISOString().slice(0, 10));

  const handleMarkImplemented = async (act) => {
    try {
      setSubmittingDecision(true);
      const res = await api.markActionImplemented(act.id);
      await onRefreshActions();
      showToast(
        `Đã ghi nhận ngày triển khai thực tế (${res.implemented_at}) cho hành động #${act.id}!`,
        'success'
      );
    } catch (err) {
      showToast(err.message || 'Không thể đánh dấu ngày triển khai', 'error');
    } finally {
      setSubmittingDecision(false);
    }
  };

  const toggleExpand = (id) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const mktCount = actions.filter((a) => a.is_marketing).length;
  const opsCount = actions.filter((a) => !a.is_marketing).length;

  const statusCounts = actions.reduce(
    (acc, a) => {
      let st = (a.status || 'PENDING').toUpperCase();
      if (st === 'PROPOSED') st = 'PENDING';
      acc[st] = (acc[st] || 0) + 1;
      return acc;
    },
    { PENDING: 0, APPROVED: 0, EDITED: 0, REJECTED: 0 }
  );

  const filteredActions = actions.filter((act) => {
    if (categoryFilter === 'MARKETING' && !act.is_marketing) return false;
    if (categoryFilter === 'OPS' && act.is_marketing) return false;
    let actStatus = (act.status || 'PENDING').toUpperCase();
    if (actStatus === 'PROPOSED') actStatus = 'PENDING';
    if (statusFilter !== 'ALL') {
      if (statusFilter === 'APPROVED') {
        if (actStatus !== 'APPROVED' && actStatus !== 'EDITED') return false;
      } else if (actStatus !== statusFilter) {
        return false;
      }
    }
    return true;
  });

  const handleGenerateStateGraph = async () => {
    try {
      setGenerating(true);
      const trace = await api.generateActions(scenarioTag, 3, 6);
      setLastTrace(trace);
      await onRefreshActions();
      showToast(
        `Đã lập xong ${trace.actions_count} đề xuất hành động mới (Đạt chuẩn kiểm định ${trace.final_critic_score}/5.0)!`,
        'success'
      );
    } catch (err) {
      showToast(err.message || 'Không thể tạo kế hoạch mới', 'error');
    } finally {
      setGenerating(false);
    }
  };

  const handleQuickApprove = async (actionId) => {
    try {
      setSubmittingDecision(true);
      const res = await api.submitActionDecision(actionId, {
        decision: 'APPROVED',
        note: 'Phê duyệt triển khai từ bảng điều hành',
        edited_content: '',
        reason_category: 'ready_to_execute',
      });
      await onRefreshActions();
      showToast(`Đã duyệt hành động #${actionId} (Người duyệt: ${res.decided_by})!`, 'success');
    } catch (err) {
      showToast(err.message || 'Không thể lưu quyết định duyệt', 'error');
    } finally {
      setSubmittingDecision(false);
    }
  };

  const handleSubmitModalDecision = async ({
    actionId,
    decision,
    edited_content,
    reason_category,
    note,
  }) => {
    try {
      setSubmittingDecision(true);
      await api.submitActionDecision(actionId, {
        decision,
        edited_content,
        reason_category,
        note,
      });
      setDecisionModal({ isOpen: false, actionItem: null, mode: 'EDITED' });
      await onRefreshActions();
      showToast(
        decision === 'EDITED'
          ? `Đã lưu nội dung chỉnh sửa & duyệt hành động #${actionId}!`
          : `Đã từ chối đề xuất #${actionId}.`,
        'success'
      );
    } catch (err) {
      showToast(err.message || 'Không thể lưu quyết định', 'error');
    } finally {
      setSubmittingDecision(false);
    }
  };

  const handleMeasureImpact = async (act) => {
    const actionId = act.id;
    const sinceDate = getActionSinceDate(act);
    try {
      setLoadingImpactId(actionId);
      const res = await api.getActionImpact(actionId, 45, sinceDate, 2);
      setImpactMap((prev) => ({ ...prev, [actionId]: res }));
    } catch (err) {
      showToast(err.message || 'Không thể đo hiệu quả', 'error');
    } finally {
      setLoadingImpactId(null);
    }
  };

  const categoryOptions = [
    { value: 'ALL', label: 'Tất cả hạng mục', count: actions.length },
    { value: 'MARKETING', label: 'Marketing & Gian hàng', icon: Megaphone, count: mktCount },
    { value: 'OPS', label: 'Sản phẩm & Kho vận', icon: Wrench, count: opsCount },
  ];

  if (!loading && loadError && actions.length === 0) {
    return <BackendErrorState message={loadError} onRetry={onRetry || onRefreshActions} />;
  }

  return (
    <div className="space-y-5">
      {/* Row 1: Header + Status Filter Tiles */}
      <Card className="space-y-4">
        <SectionHeader
          icon={Megaphone}
          title="Đề xuất hành động cụ thể cho Shop"
          subtitle="Mỗi việc cần làm đều được sắp xếp theo mức độ ưu tiên, có hạn hoàn thành và gắn kèm đánh giá thực tế của khách hàng"
          actions={
            userRole !== 'cskh' && (
              <Button
                variant="primary"
                size="md"
                disabled={generating}
                onClick={handleGenerateStateGraph}
              >
                <Sparkles className={`w-4 h-4 ${generating ? 'animate-spin' : ''}`} />
                <span>{generating ? 'Đang lập kế hoạch...' : 'Tạo kế hoạch mới'}</span>
              </Button>
            )
          }
        />

        {/* 4 Status Filter Pills */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {[
            { key: 'ALL', label: 'Tổng số đề xuất', count: actions.length, color: 'text-slate-900 dark:text-white' },
            { key: 'PENDING', label: 'Đang chờ duyệt', count: statusCounts.PENDING, color: 'text-amber-600 dark:text-amber-400' },
            {
              key: 'APPROVED',
              label: 'Đã phê duyệt',
              count: statusCounts.APPROVED + statusCounts.EDITED,
              color: 'text-emerald-600 dark:text-emerald-400',
            },
            { key: 'REJECTED', label: 'Đã từ chối', count: statusCounts.REJECTED, color: 'text-rose-600 dark:text-rose-400' },
          ].map((tile) => {
            const active = statusFilter === tile.key;
            return (
              <button
                key={tile.key}
                type="button"
                onClick={() => setStatusFilter(tile.key)}
                className={`p-3.5 rounded-xl border text-left transition ${
                  active
                    ? 'border-indigo-500 bg-indigo-50/50 dark:bg-indigo-950/40 ring-1 ring-indigo-500'
                    : 'border-slate-200/80 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/40 hover:bg-slate-100/70 dark:hover:bg-slate-800'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-500 dark:text-slate-400">{tile.label}</span>
                  {loading && <Loader2 className="w-3.5 h-3.5 animate-spin text-indigo-500 shrink-0" />}
                </div>
                <div className={`text-2xl font-bold tabular-nums mt-0.5 ${tile.color}`}>
                  {loading && actions.length === 0 ? '—' : tile.count}
                </div>
              </button>
            );
          })}
        </div>

        {/* Category Filter Bar */}
        <div className="flex items-center justify-between flex-wrap gap-3 pt-1">
          <Segmented
            options={categoryOptions}
            value={categoryFilter}
            onChange={setCategoryFilter}
          />

          <div className="flex items-center gap-3 flex-wrap">
            {onToggleIncludeArchived && (
              <label className="inline-flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={includeArchived}
                  onChange={(e) => onToggleIncludeArchived(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                <span>Hiển thị cả lịch sử đã lưu trữ</span>
              </label>
            )}

            {statusFilter !== 'ALL' && (
              <Button variant="ghost" size="sm" onClick={() => setStatusFilter('ALL')}>
                Xóa bộ lọc trạng thái ({STATUS_META[statusFilter]?.label || statusFilter})
              </Button>
            )}
          </div>
        </div>
      </Card>

      {/* Row 2: Action Proposals List */}
      {loading ? (
        <Card>
          <LoadingState title="Đang tải danh sách kế hoạch hành động..." />
        </Card>
      ) : filteredActions.length === 0 ? (
        <Card>
          <EmptyState
            icon={Megaphone}
            title="Không có đề xuất hành động nào khớp bộ lọc"
            description="Bạn có thể chuyển sang xem Tất cả hạng mục hoặc bấm nút Tạo kế hoạch mới."
          />
        </Card>
      ) : (
        <div className="space-y-3.5">
          {filteredActions.map((act) => {
            const typeMeta = ACTION_TYPE_META[act.action_type] || {
              label: act.action_type,
              category: act.is_marketing ? 'Marketing' : 'Vận hành & Sản phẩm',
              tone: 'neutral',
            };
            const statusUpper = (act.status || 'PENDING').toUpperCase();
            const statusInfo = STATUS_META[statusUpper] || STATUS_META.PENDING;
            const evIds = act.evidence_review_ids || [];
            const isExpanded = expandedIds.has(act.id);
            const impactData = impactMap[act.id];

            const priorityTier =
              act.priority_score >= 2.5
                ? { label: 'Ưu tiên cao', tone: 'danger' }
                : act.priority_score >= 1.5
                ? { label: 'Ưu tiên vừa', tone: 'warning' }
                : { label: 'Ưu tiên thấp', tone: 'neutral' };

            return (
              <Card key={act.id} className="space-y-3.5">
                {/* Top Summary Line */}
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div className="space-y-1.5 min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge tone={act.is_marketing ? 'info' : 'warning'}>
                        {act.is_marketing ? 'Marketing' : 'Sản phẩm & Kho'}
                      </Badge>
                      <Badge tone={typeMeta.tone}>{typeMeta.label}</Badge>
                      <Badge tone={priorityTier.tone}>{priorityTier.label}</Badge>
                      <InfoTip
                        text={`Điểm ưu tiên: ${act.priority_score} | Mức độ tác động: ${
                          IMPACT_LABELS[act.impact] || act.impact
                        } | Công sức: ${EFFORT_LABELS[act.effort] || act.effort}.`}
                      />
                    </div>

                    <h3 className="text-base font-bold text-slate-900 dark:text-white leading-snug">
                      {act.title}
                    </h3>
                  </div>

                  {/* Status Badge */}
                  <div className="flex items-center gap-2 shrink-0">
                    {act.is_archived && <Badge tone="neutral">Đã lưu trữ</Badge>}
                    <Badge tone={statusInfo.tone}>{statusInfo.label}</Badge>
                  </div>
                </div>

                {/* Concise Preview (Always visible) */}
                <p className="text-sm text-slate-700 dark:text-slate-300 leading-relaxed">
                  {act.what_to_do}
                </p>

                <div className="flex items-center gap-4 flex-wrap text-xs text-slate-500 dark:text-slate-400">
                  <span className="inline-flex items-center gap-1.5">
                    <Clock className="w-3.5 h-3.5 text-amber-500 shrink-0" />
                    <span>{act.how_and_when}</span>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <Target className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                    <span>Mục tiêu: {act.success_metric}</span>
                  </span>
                </div>

                {/* Action Bar: Details toggle + Evidence + Approve / Edit / Reject */}
                <div className="pt-3 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between flex-wrap gap-3">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => toggleExpand(act.id)}
                    >
                      <ChevronDown
                        className={`w-4 h-4 transition-transform ${
                          isExpanded ? 'rotate-180' : ''
                        }`}
                      />
                      <span>{isExpanded ? 'Thu gọn chi tiết' : 'Xem chi tiết & đo hiệu quả'}</span>
                    </Button>

                    {evIds.length > 0 && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => onOpenEvidence(evIds, act.title)}
                      >
                        <FileSearch className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        <span>Xem {evIds.length} đánh giá gốc</span>
                      </Button>
                    )}

                    {userRole !== 'cskh' && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => toggleAssetPanel(act.id)}
                      >
                        <FileText className="w-3.5 h-3.5 text-purple-600 dark:text-purple-400" />
                        <span>
                          {assetsOpenIds.has(act.id)
                            ? 'Ẩn nội dung Marketing'
                            : 'Tạo nội dung Marketing'}
                        </span>
                      </Button>
                    )}
                  </div>

                  {/* Approval Gate Buttons (Owner / Admin only) */}
                  {userRole !== 'cskh' && (
                    <div className="flex items-center gap-2 flex-wrap">
                      {(statusUpper === 'APPROVED' || statusUpper === 'EDITED') &&
                        !act.implemented_at && (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={submittingDecision}
                            onClick={() => handleMarkImplemented(act)}
                          >
                            <Zap className="w-3.5 h-3.5 text-amber-500" />
                            <span>Đánh dấu đã triển khai</span>
                          </Button>
                        )}
                      {act.implemented_at && (
                        <Badge tone="info">Triển khai: {act.implemented_at}</Badge>
                      )}
                      <Button
                        variant="success"
                        size="sm"
                        disabled={submittingDecision}
                        onClick={() => handleQuickApprove(act.id)}
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Duyệt</span>
                      </Button>

                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          setDecisionModal({ isOpen: true, actionItem: act, mode: 'EDITED' })
                        }
                      >
                        <Edit3 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        <span>Sửa</span>
                      </Button>

                      <Button
                        variant="danger"
                        size="sm"
                        onClick={() =>
                          setDecisionModal({ isOpen: true, actionItem: act, mode: 'REJECTED' })
                        }
                      >
                        <XCircle className="w-3.5 h-3.5" />
                        <span>Từ chối</span>
                      </Button>
                    </div>
                  )}
                </div>

                {/* Stage 3: Ready-to-Use Marketing Assets Drawer */}
                {assetsOpenIds.has(act.id) && (
                  <div className="pt-3 border-t border-slate-100 dark:border-slate-800 space-y-3 animate-fade-in">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div className="text-xs font-bold text-purple-700 dark:text-purple-300 flex items-center gap-1.5">
                        <Megaphone className="w-3.5 h-3.5" />
                        <span>Nội dung Marketing sẵn dùng (bám sát phản hồi thực tế)</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className={typeMeta.badgeClass}>Kênh: {typeMeta.label}</span>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={generatingAssetsId === act.id}
                          onClick={() => handleGenerateAssets(act.id)}
                        >
                          {generatingAssetsId === act.id ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Sparkles className="w-3.5 h-3.5" />
                          )}
                          <span>
                            {generatingAssetsId === act.id
                              ? 'Đang viết...'
                              : (assetsMap[act.id] || []).length > 0
                              ? 'Tạo bộ nội dung mới'
                              : 'Sinh nội dung ngay'}
                          </span>
                        </Button>
                      </div>
                    </div>

                    {loadingAssetsId === act.id ? (
                      <LoadingState compact title="Đang tải các mẫu nội dung đã tạo..." />
                    ) : (assetsMap[act.id] || []).length === 0 ? (
                      <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/40 text-xs text-slate-500 text-center">
                        Chưa có nội dung nào. Bấm <strong>Sinh nội dung ngay</strong> để AI soạn sẵn bài đăng, kịch bản video 30s, FAQ và tin nhắn CSKH.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {(assetsMap[act.id] || []).map((asset) => (
                          <div
                            key={asset.id}
                            className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/80 dark:border-slate-700 space-y-2 text-xs"
                          >
                            <div className="flex items-center justify-between gap-2 flex-wrap">
                              <div className="flex items-center gap-1.5">
                                <Badge tone="purple">
                                  {ASSET_LABELS[asset.asset_type] || asset.asset_type}
                                </Badge>
                                <Badge
                                  tone={
                                    asset.status === 'PUBLISHED'
                                      ? 'success'
                                      : asset.status === 'APPROVED'
                                      ? 'info'
                                      : 'neutral'
                                  }
                                >
                                  {asset.status}
                                </Badge>
                              </div>
                              <div className="flex items-center gap-1.5">
                                <select
                                  value={asset.status || 'DRAFT'}
                                  onChange={(e) =>
                                    handleUpdateAssetStatus(act.id, asset.id, e.target.value)
                                  }
                                  className="h-7 px-1.5 text-[11px] rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                                >
                                  <option value="DRAFT">Nháp</option>
                                  <option value="APPROVED">Đã duyệt</option>
                                  <option value="PUBLISHED">Đã đăng</option>
                                </select>
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => {
                                    navigator.clipboard?.writeText(asset.content || '');
                                    showToast?.('Đã sao chép nội dung vào khay nhớ tạm!', 'success');
                                  }}
                                >
                                  <Copy className="w-3 h-3" />
                                  <span>Copy</span>
                                </Button>
                              </div>
                            </div>
                            <div className="font-semibold text-slate-900 dark:text-white">
                              {asset.title}
                            </div>
                            <pre className="whitespace-pre-wrap font-sans text-xs text-slate-700 dark:text-slate-200 leading-relaxed bg-white dark:bg-slate-900 p-2.5 rounded-lg border border-slate-200/70 dark:border-slate-800 max-h-48 overflow-y-auto">
                              {asset.content}
                            </pre>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Expanded 4-Pillar Detail + Pre/Post Impact Measurement */}
                {isExpanded && (
                  <div className="pt-3 border-t border-slate-100 dark:border-slate-800 space-y-4 animate-fade-in">
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
                      <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-800 space-y-1">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-600 dark:text-indigo-400">
                          <Zap className="w-3.5 h-3.5" /> 1. Các bước thực hiện cụ thể
                        </div>
                        <p className="text-xs sm:text-sm text-slate-700 dark:text-slate-200 leading-relaxed">
                          {act.what_to_do}
                        </p>
                      </div>

                      <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-800 space-y-1">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-rose-600 dark:text-rose-400">
                          <BarChart3 className="w-3.5 h-3.5" /> 2. Vì sao cần làm (Căn cứ số liệu)
                        </div>
                        <p className="text-xs sm:text-sm text-slate-700 dark:text-slate-200 leading-relaxed">
                          {act.why_rationale}
                        </p>
                      </div>

                      <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-800 space-y-1">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-600 dark:text-amber-400">
                          <Clock className="w-3.5 h-3.5" /> 3. Kênh & thời hạn hoàn thành
                        </div>
                        <p className="text-xs sm:text-sm text-slate-700 dark:text-slate-200 leading-relaxed">
                          {act.how_and_when}
                        </p>
                      </div>

                      <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-800 space-y-1">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-600 dark:text-emerald-400">
                          <Target className="w-3.5 h-3.5" /> 4. Tiêu chí đo lường thành công
                        </div>
                        <p className="text-xs sm:text-sm text-slate-700 dark:text-slate-200 leading-relaxed">
                          {act.success_metric}
                        </p>
                      </div>
                    </div>

                    {/* Evidence Chips + Impact Measurement Trigger */}
                    <div className="p-3.5 rounded-xl bg-slate-50/80 dark:bg-slate-800/40 border border-slate-200/70 dark:border-slate-800 flex items-center justify-between flex-wrap gap-3 text-xs">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-slate-500">Mã đánh giá gốc:</span>
                        {evIds.map((rid) => (
                          <button
                            key={rid}
                            type="button"
                            onClick={() => onOpenEvidence([rid], act.title)}
                            className="px-2 py-0.5 rounded font-mono font-semibold bg-white dark:bg-slate-900 text-indigo-600 dark:text-indigo-400 border border-slate-200 dark:border-slate-700 hover:border-indigo-400 transition"
                          >
                            #{rid}
                          </button>
                        ))}
                        {act.critic_passed && (
                          <Badge tone="success" className="ml-1">
                            <ShieldCheck className="w-3 h-3" /> Đạt 7/7 quy tắc an toàn
                          </Badge>
                        )}
                      </div>

                      <div className="flex items-center gap-2 flex-wrap">
                        <label className="text-slate-500">Mốc ngày áp dụng:</label>
                        <input
                          type="date"
                          value={getActionSinceDate(act)}
                          onChange={(e) =>
                            setSinceDateMap((prev) => ({ ...prev, [act.id]: e.target.value }))
                          }
                          className="h-8 px-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                        />
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={loadingImpactId === act.id}
                          onClick={() => handleMeasureImpact(act)}
                        >
                          {loadingImpactId === act.id ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin text-indigo-600" />
                          ) : (
                            <BarChart3 className="w-3.5 h-3.5 text-indigo-600" />
                          )}
                          <span>
                            {loadingImpactId === act.id
                              ? 'Đang tính...'
                              : 'Đo hiệu quả trước / sau'}
                          </span>
                        </Button>
                      </div>
                    </div>

                    {/* Impact Result Box */}
                    {impactData && (
                      <div className="p-4 rounded-xl bg-indigo-50/60 dark:bg-indigo-950/30 border border-indigo-200/80 dark:border-indigo-800/60 space-y-2 text-xs">
                        <div className="font-bold text-slate-900 dark:text-white">
                          Kết quả đối chiếu trước và sau ngày{' '}
                          {impactData.milestone_date || getActionSinceDate(act)}
                        </div>
                        {impactData.status === 'insufficient_data' ||
                        impactData.status === 'missing_milestone_date' ||
                        impactData.status === 'invalid_date_format' ||
                        !impactData.pre_window ||
                        !impactData.post_window ? (
                          <p className="text-amber-700 dark:text-amber-300">
                            {impactData.note || 'Chưa đủ dữ liệu đối chiếu cho mốc ngày đã chọn.'}
                            {impactData.pre_window && impactData.post_window ? (
                              <>
                                {' '}
                                (Trước: {impactData.pre_window.total || 0} mẫu, Sau:{' '}
                                {impactData.post_window.total || 0} mẫu). Hãy điều chỉnh mốc ngày
                                phù hợp với giai đoạn có đánh giá cả trước và sau can thiệp.
                              </>
                            ) : null}
                          </p>
                        ) : (
                          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                            <div className="p-2.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200/60 dark:border-slate-800">
                              <div className="text-slate-400">Trước khi áp dụng</div>
                              <div className="font-bold text-rose-600 dark:text-rose-400 text-sm mt-0.5">
                                {impactData.pre_window?.neg_pct}% phàn nàn ({impactData.pre_window?.total} mẫu)
                              </div>
                            </div>
                            <div className="p-2.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200/60 dark:border-slate-800">
                              <div className="text-slate-400">Sau khi áp dụng</div>
                              <div className="font-bold text-emerald-600 dark:text-emerald-400 text-sm mt-0.5">
                                {impactData.post_window?.neg_pct}% phàn nàn ({impactData.post_window?.total} mẫu)
                              </div>
                            </div>
                            <div className="p-2.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200/60 dark:border-slate-800">
                              <div className="text-slate-400">Mức thay đổi</div>
                              <div className="font-bold text-indigo-600 dark:text-indigo-400 text-sm mt-0.5">
                                {impactData.delta_pp > 0
                                  ? `Tăng +${impactData.delta_pp}%`
                                  : impactData.delta_pp < 0
                                  ? `Giảm ${Math.abs(impactData.delta_pp)}%`
                                  : 'Không đổi'}{' '}
                                ({impactData.status === 'improved'
                                  ? 'Cải thiện rõ rệt'
                                  : impactData.status === 'worsened'
                                  ? 'Tăng phàn nàn đáng kể'
                                  : 'Chưa biến động lớn'})
                              </div>
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {/* Row 3: Collapsible Technical Critic & Trace Info */}
      <Collapsible
        title="Chi tiết kỹ thuật: 7 quy tắc kiểm định tự động (R1–R7) & thông số chạy AI"
        badge={
          lastTrace ? (
            <Badge tone="success">
              Điểm kiểm định: {lastTrace.final_critic_score}/5.0 ({lastTrace.duration_ms}ms)
            </Badge>
          ) : null
        }
      >
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 pt-1">
          {CRITIC_RULES_SUMMARY.map((r) => (
            <div
              key={r.id}
              className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200/70 dark:border-slate-800 space-y-1"
            >
              <div className="flex items-center gap-1.5 font-bold text-indigo-600 dark:text-indigo-400">
                <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                <span>
                  {r.id}: {r.name}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
                {r.desc}
              </p>
            </div>
          ))}
        </div>
      </Collapsible>

      {/* Edit / Reject Modal */}
      <DecisionModal
        isOpen={decisionModal.isOpen}
        onClose={() => setDecisionModal((prev) => ({ ...prev, isOpen: false }))}
        actionItem={decisionModal.actionItem}
        mode={decisionModal.mode}
        onSubmit={handleSubmitModalDecision}
        submitting={submittingDecision}
      />
    </div>
  );
}

// CreBy: MenBoyBMN
