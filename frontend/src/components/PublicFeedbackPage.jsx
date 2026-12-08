import React, { useEffect, useState } from 'react';
import { Star, Store, CheckCircle2, AlertTriangle, Loader2, Send } from 'lucide-react';
import { api } from '../api/client';
import { Button, Card } from './ui';

export default function PublicFeedbackPage({ qrToken }) {
  const [branchInfo, setBranchInfo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');
  const [rating, setRating] = useState(5);
  const [text, setText] = useState('');
  const [customerName, setCustomerName] = useState('');
  const [customerContact, setCustomerContact] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getPublicFeedbackInfo(qrToken)
      .then((res) => {
        if (active) {
          setBranchInfo(res);
          setErrorMsg('');
        }
      })
      .catch((err) => {
        if (active) {
          setErrorMsg(err.message || 'Mã QR góp ý không hợp lệ hoặc đã tạm ngưng.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [qrToken]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (text.trim().length < 2) return;
    try {
      setSubmitting(true);
      await api.submitPublicFeedback(qrToken, {
        rating,
        text: text.trim(),
        customer_name: customerName.trim() || null,
        customer_contact: customerContact.trim() || null,
      });
      setSubmitted(true);
    } catch (err) {
      setErrorMsg(err.message || 'Không thể gửi góp ý. Vui lòng thử lại.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-b from-emerald-50 via-white to-slate-50 dark:from-slate-950 dark:to-slate-900 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        {loading ? (
          <Card className="text-center py-12">
            <Loader2 className="w-7 h-7 animate-spin text-emerald-600 mx-auto" />
            <p className="text-xs text-slate-500 mt-3">Đang tải thông tin chi nhánh...</p>
          </Card>
        ) : errorMsg && !branchInfo ? (
          <Card className="text-center py-10 space-y-3">
            <AlertTriangle className="w-10 h-10 text-amber-500 mx-auto" />
            <div className="text-base font-bold text-slate-900 dark:text-white">
              Không tìm thấy biểu mẫu góp ý
            </div>
            <p className="text-xs text-slate-500">{errorMsg}</p>
          </Card>
        ) : submitted ? (
          <Card className="text-center py-10 space-y-4">
            <CheckCircle2 className="w-12 h-12 text-emerald-600 mx-auto" />
            <div>
              <h1 className="text-lg font-bold text-slate-900 dark:text-white">
                Cảm ơn bạn đã góp ý!
              </h1>
              <p className="text-xs text-slate-600 dark:text-slate-300 mt-1.5">
                Phản hồi của bạn tại <strong>{branchInfo?.branch_name}</strong> đã được ghi nhận.
                Đội ngũ CSKH sẽ tiếp thu và hỗ trợ nếu bạn để lại thông tin liên hệ.
              </p>
            </div>
          </Card>
        ) : (
          <Card className="space-y-5 shadow-lg">
            <div className="flex items-start gap-3 pb-3 border-b border-slate-100 dark:border-slate-800">
              <div className="w-10 h-10 rounded-xl bg-emerald-600 text-white flex items-center justify-center shrink-0">
                <Store className="w-5 h-5" />
              </div>
              <div>
                <h1 className="text-base font-bold text-slate-900 dark:text-white">
                  {branchInfo?.shop_name}
                </h1>
                <div className="text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                  {branchInfo?.branch_name}
                </div>
                {branchInfo?.address && (
                  <p className="text-[11px] text-slate-500 mt-0.5">{branchInfo.address}</p>
                )}
              </div>
            </div>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-slate-700 dark:text-slate-200 block">
                  Mức độ hài lòng của bạn
                </label>
                <div className="flex items-center justify-center gap-2 py-2 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                  {[1, 2, 3, 4, 5].map((star) => (
                    <button
                      key={star}
                      type="button"
                      onClick={() => setRating(star)}
                      className="p-1.5 transition-transform hover:scale-110"
                      aria-label={`${star} sao`}
                    >
                      <Star
                        className={`w-7 h-7 ${
                          star <= rating
                            ? 'fill-amber-400 text-amber-400'
                            : 'text-slate-300 dark:text-slate-600'
                        }`}
                      />
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Trải nghiệm sản phẩm & dịch vụ tại quầy *
                </label>
                <textarea
                  required
                  rows={4}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder="Chia sẻ cảm nhận về chất lượng sản phẩm, giá cả hoặc thái độ nhân viên..."
                  className="w-full p-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    Tên của bạn (tùy chọn)
                  </label>
                  <input
                    type="text"
                    value={customerName}
                    onChange={(e) => setCustomerName(e.target.value)}
                    placeholder="VD: Anh Minh"
                    className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    SĐT / Zalo để CSKH hỗ trợ lại
                  </label>
                  <input
                    type="text"
                    value={customerContact}
                    onChange={(e) => setCustomerContact(e.target.value)}
                    placeholder="VD: 0901..."
                    className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                  />
                </div>
              </div>

              {errorMsg && (
                <div className="text-xs text-rose-600 font-medium">{errorMsg}</div>
              )}

              <Button
                type="submit"
                variant="success"
                disabled={submitting || text.trim().length < 2}
                className="w-full"
              >
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Send className="w-4 h-4" />
                )}
                <span>Gửi góp ý ngay</span>
              </Button>
            </form>
          </Card>
        )}
      </div>
    </div>
  );
}

// CreBy: MenBoyBMN
