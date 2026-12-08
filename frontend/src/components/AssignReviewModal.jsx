import React, { useEffect, useState } from 'react';
import { UserCheck, AlertTriangle, ShieldCheck, Loader2, Send } from 'lucide-react';
import { api } from '../api/client';
import { Modal, Button, Badge } from './ui';

const QUICK_NOTES = [
  'Khách bức xúc, kiểm tra kỹ lịch sử đơn rồi xin lỗi & đề xuất đổi 1-1 qua chat sàn.',
  'Hướng dẫn khách cách xử lý mùi nhựa/bảo quản trước, nếu vẫn không hài lòng hỗ trợ đổi.',
  'Hỏi rõ mã đơn và ảnh lỗi qua chat sàn để báo bộ phận kho kiểm tra lô hàng.',
];

export default function AssignReviewModal({
  isOpen,
  onClose,
  scenarioTag,
  review,
  onAssigned,
  showToast,
}) {
  const [staff, setStaff] = useState([]);
  const [loadingStaff, setLoadingStaff] = useState(false);
  const [selectedUserId, setSelectedUserId] = useState('');
  const [ownerNote, setOwnerNote] = useState('');
  const [priority, setPriority] = useState('NORMAL');
  const [requireApproval, setRequireApproval] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen || !scenarioTag) return;
    let active = true;
    setLoadingStaff(true);
    const existing = review?.assignment;
    setSelectedUserId(
      existing?.assigned_to_user_id ? String(existing.assigned_to_user_id) : ''
    );
    setOwnerNote(existing?.owner_note || '');
    const hasRating = review?.rating !== null && review?.rating !== undefined;
    const isUrgentDefault =
      existing?.priority === 'URGENT' ||
      (hasRating && Number(review.rating) <= 2) ||
      (!hasRating && String(review?.overall_sentiment || '').toLowerCase() === 'negative');
    setPriority(isUrgentDefault ? 'URGENT' : 'NORMAL');
    setRequireApproval(Boolean(existing?.require_owner_approval));

    api
      .getCskhWorkload(scenarioTag)
      .then((res) => {
        if (!active) return;
        const list = res?.staff || [];
        setStaff(list);
        if (!existing?.assigned_to_user_id && list.length > 0) {
          setSelectedUserId(String(list[0].user_id));
        }
      })
      .catch((err) => {
        if (active) {
          showToast?.(err.message || 'Không tải được danh sách nhân viên CSKH', 'error');
        }
      })
      .finally(() => {
        if (active) setLoadingStaff(false);
      });

    return () => {
      active = false;
    };
  }, [isOpen, scenarioTag, review, showToast]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!review?.review_id || !selectedUserId) return;
    try {
      setSubmitting(true);
      const res = await api.assignReview(review.review_id, {
        scenario_tag: scenarioTag,
        assigned_to_user_id: Number(selectedUserId),
        owner_note: ownerNote.trim(),
        priority,
        require_owner_approval: requireApproval,
      });
      showToast?.(
        `Đã giao đánh giá #${review.review_id} cho ${
          res?.assignment?.assigned_to_name || 'CSKH'
        }!`,
        'success'
      );
      onAssigned?.(res?.assignment);
      onClose();
    } catch (err) {
      showToast?.(err.message || 'Không thể giao đánh giá cho CSKH', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      icon={UserCheck}
      title={
        review?.assignment?.assigned_to_user_id
          ? `Đổi người xử lý đánh giá #${review?.review_id || ''}`
          : `Giao đánh giá #${review?.review_id || ''} cho CSKH`
      }
      subtitle="Chọn nhân viên CSKH phù hợp theo tải việc hiện tại kèm ghi chú chỉ đạo"
      maxWidth="max-w-lg"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {review && (
          <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700 text-xs space-y-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-mono font-bold text-slate-800 dark:text-slate-100">
                #{review.review_id}
              </span>
              <Badge
                tone={
                  (review.rating !== null && review.rating !== undefined && Number(review.rating) <= 2) ||
                  (review.rating == null && String(review.overall_sentiment || '').toLowerCase() === 'negative')
                    ? 'danger'
                    : 'warning'
                }
              >
                {review.rating !== null && review.rating !== undefined ? `${review.rating}★` : 'Không sao'}
              </Badge>
              {review.variation && (
                <span className="text-slate-500 dark:text-slate-400">{review.variation}</span>
              )}
            </div>
            <p className="text-slate-700 dark:text-slate-200 line-clamp-3 leading-relaxed">
              “{review.text_raw}”
            </p>
          </div>
        )}

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
            Chọn nhân viên CSKH phụ trách
          </label>
          {loadingStaff ? (
            <div className="flex items-center gap-2 text-xs text-slate-500 py-2">
              <Loader2 className="w-4 h-4 animate-spin text-indigo-500" />
              <span>Đang tải danh sách CSKH và tải việc...</span>
            </div>
          ) : staff.length === 0 ? (
            <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-xs text-amber-800 dark:text-amber-200">
              Chưa có tài khoản CSKH nào được phân quyền vào gian hàng này. Hãy vào mục{' '}
              <strong>Quản lý đội ngũ</strong> để thêm CSKH.
            </div>
          ) : (
            <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
              {staff.map((member) => {
                const checked = String(member.user_id) === String(selectedUserId);
                return (
                  <label
                    key={member.user_id}
                    className={`flex items-center justify-between gap-2 p-2.5 rounded-xl border cursor-pointer transition ${
                      checked
                        ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-950/40'
                        : 'border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600'
                    }`}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <input
                        type="radio"
                        name="cskh_assignee"
                        value={member.user_id}
                        checked={checked}
                        onChange={(e) => setSelectedUserId(e.target.value)}
                        className="text-indigo-600"
                      />
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-slate-900 dark:text-white truncate">
                          {member.full_name}
                        </div>
                        <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                          {member.email}
                        </div>
                      </div>
                    </div>
                    <Badge tone={member.open_count >= 5 ? 'warning' : 'neutral'}>
                      {member.open_count} ca đang mở
                    </Badge>
                  </label>
                );
              })}
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
              Mức độ ưu tiên
            </label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setPriority('NORMAL')}
                className={`px-3 py-2 rounded-xl border text-xs font-semibold transition ${
                  priority === 'NORMAL'
                    ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300'
                    : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                }`}
              >
                Bình thường
              </button>
              <button
                type="button"
                onClick={() => setPriority('URGENT')}
                className={`px-3 py-2 rounded-xl border text-xs font-semibold flex items-center justify-center gap-1 transition ${
                  priority === 'URGENT'
                    ? 'border-rose-500 bg-rose-50 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300'
                    : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                }`}
              >
                <AlertTriangle className="w-3.5 h-3.5" />
                <span>Khẩn cấp</span>
              </button>
            </div>
          </div>

          <div className="flex items-end">
            <label className="w-full flex items-center gap-2 p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/50 cursor-pointer text-xs text-slate-700 dark:text-slate-200">
              <input
                type="checkbox"
                checked={requireApproval}
                onChange={(e) => setRequireApproval(e.target.checked)}
                className="rounded border-slate-300 text-indigo-600"
              />
              <ShieldCheck className="w-4 h-4 text-amber-500 shrink-0" />
              <span>Cần tôi duyệt trước khi gửi</span>
            </label>
          </div>
        </div>

        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
            Ghi chú chỉ đạo cho CSKH
          </label>
          <textarea
            rows={3}
            value={ownerNote}
            onChange={(e) => setOwnerNote(e.target.value)}
            maxLength={600}
            placeholder="VD: Kiểm tra giúp mình đơn này bị lỗi khóa hay rách, ưu tiên đổi mới 1-1 qua chat sàn..."
            className="w-full text-xs sm:text-sm p-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <div className="flex flex-wrap gap-1.5 mt-2">
            {QUICK_NOTES.map((note, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => setOwnerNote(note)}
                className="text-[11px] px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-indigo-50 hover:text-indigo-700 dark:hover:bg-indigo-950/60 dark:hover:text-indigo-300 transition text-left"
              >
                + {note.slice(0, 44)}...
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
          <Button variant="ghost" size="sm" onClick={onClose}>
            Hủy
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={submitting || !selectedUserId || staff.length === 0}
          >
            {submitting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Send className="w-3.5 h-3.5" />
            )}
            <span>{submitting ? 'Đang gửi...' : 'Gửi đánh giá cho CSKH'}</span>
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// CreBy: MenBoyBMN
