import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ArrowRight,
  ArrowLeft,
  Loader2,
  Sparkles,
} from 'lucide-react';
import { api } from '../api/client';
import {
  ALL_SHOP_TYPES,
  INDUSTRY_FALLBACK_OPTIONS,
  getShopTypeMeta,
} from '../constants/taxonomy';
import { Modal, Button, Badge } from './ui';
import ShopTypeIcon from './ShopTypeIcon';

export default function CreateShopWizardModal({
  isOpen,
  onClose,
  onCreated,
  showToast,
}) {
  const [step, setStep] = useState(1);
  const [shopType, setShopType] = useState('shopee');
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [industry, setIndustry] = useState('raincoat');
  const [industries, setIndustries] = useState(INDUSTRY_FALLBACK_OPTIONS);
  const [initialBranchName, setInitialBranchName] = useState('');
  const [initialBranchAddress, setInitialBranchAddress] = useState('');
  const [replyWebhookUrl, setReplyWebhookUrl] = useState('');
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setStep(1);
      setShopType('shopee');
      setName('');
      setSlug('');
      setIndustry('raincoat');
      setInitialBranchName('');
      setInitialBranchAddress('');
      setReplyWebhookUrl('');
      api
        .getIndustries()
        .then((res) => {
          if (Array.isArray(res?.industries) && res.industries.length > 0) {
            setIndustries(res.industries);
          }
        })
        .catch(() => {});
    }
  }, [isOpen]);

  const typeMeta = getShopTypeMeta(shopType);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!name.trim()) {
      showToast?.('Vui lòng nhập tên gian hàng.', 'error');
      setStep(2);
      return;
    }
    try {
      setCreating(true);
      const payload = {
        name: name.trim(),
        shop_type: shopType,
        industry,
      };
      if (slug.trim()) payload.slug = slug.trim().toLowerCase();
      if (shopType === 'offline_store' && initialBranchName.trim()) {
        payload.initial_branch_name = initialBranchName.trim();
        payload.initial_branch_address = initialBranchAddress.trim();
      }
      if (shopType === 'website' && replyWebhookUrl.trim()) {
        payload.reply_webhook_url = replyWebhookUrl.trim();
      }
      const created = await api.createWorkspaceShop(payload);
      showToast?.(`Đã tạo gian hàng "${created.name}" (${typeMeta.label}).`, 'success');
      onCreated?.(created);
      onClose?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo gian hàng mới.', 'error');
    } finally {
      setCreating(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Tạo gian hàng độc lập mới"
      subtitle={`Bước ${step}/3 — Mỗi gian hàng gắn cố định với 1 kênh để tối ưu giao diện, phân tích AI & CSKH`}
      maxWidth="max-w-3xl"
    >
      <div className="space-y-5">
        {/* Progress Stepper */}
        <div className="flex items-center gap-2 text-xs">
          {[
            { num: 1, label: '1. Chọn loại kênh' },
            { num: 2, label: '2. Thông tin gian hàng' },
            { num: 3, label: '3. Khởi tạo kênh' },
          ].map((s) => (
            <div
              key={s.num}
              className={`flex-1 py-2 px-3 rounded-xl border font-semibold text-center transition-colors ${
                step === s.num
                  ? 'bg-indigo-50 border-indigo-300 text-indigo-700 dark:bg-indigo-950/50 dark:border-indigo-700 dark:text-indigo-300'
                  : step > s.num
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-300'
                  : 'bg-slate-50 border-slate-200 text-slate-400 dark:bg-slate-800/50 dark:border-slate-700'
              }`}
            >
              {s.label}
            </div>
          ))}
        </div>

        {/* Step 1: Select Shop Type */}
        {step === 1 && (
          <div className="space-y-3">
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Chọn <strong>duy nhất 1 nền tảng / mô hình</strong> mà gian hàng này phục vụ.
              Dữ liệu, quy tắc an toàn CSKH và bảng điều khiển sẽ được tách biệt hoàn toàn với các gian hàng khác:
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {ALL_SHOP_TYPES.map((t) => {
                const selected = shopType === t.code;
                return (
                  <button
                    key={t.code}
                    type="button"
                    onClick={() => setShopType(t.code)}
                    className={`text-left p-4 rounded-2xl border-2 transition-all ${
                      selected
                        ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-950/40 shadow-sm'
                        : 'border-slate-200 dark:border-slate-700/80 hover:border-slate-300 dark:hover:border-slate-600 bg-white dark:bg-slate-900'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2.5">
                        <ShopTypeIcon shopType={t.code} size="md" />
                        <div>
                          <div className="text-sm font-bold text-slate-900 dark:text-white">
                            {t.label}
                          </div>
                          <div className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                            {t.category}
                          </div>
                        </div>
                      </div>
                      {selected && <CheckCircle2 className="w-5 h-5 text-indigo-600 shrink-0" />}
                    </div>
                    <p className="mt-2.5 text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
                      {t.description}
                    </p>
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      <Badge tone={t.allowManualEntry ? 'success' : 'neutral'}>
                        {t.allowManualEntry ? 'Hỗ trợ nhập tay / QR' : 'Chỉ API / Excel / CSV'}
                      </Badge>
                      <Badge tone={t.supportsReplyPush ? 'info' : 'warning'}>
                        {t.supportsReplyPush ? 'Đẩy trả lời lên kênh' : 'Kịch bản & Xuất file'}
                      </Badge>
                    </div>
                  </button>
                );
              })}
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="secondary" onClick={onClose}>
                Hủy
              </Button>
              <Button variant="primary" onClick={() => setStep(2)}>
                <span>Tiếp tục ({typeMeta.label})</span>
                <ArrowRight className="w-4 h-4" />
              </Button>
            </div>
          </div>
        )}

        {/* Step 2: Basic Info */}
        {step === 2 && (
          <div className="space-y-4">
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700 flex items-center justify-between">
              <div className="text-xs">
                <span className="text-slate-500">Kênh đã chọn: </span>
                <strong className="text-slate-900 dark:text-white">{typeMeta.label}</strong>
              </div>
              <button
                type="button"
                onClick={() => setStep(1)}
                className="text-xs font-semibold text-indigo-600 dark:text-indigo-400 hover:underline"
              >
                Đổi loại kênh
              </button>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                Tên gian hàng / Chi nhánh *
              </label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={`VD: ${typeMeta.shortLabel} - Áo mưa An Tâm`}
                className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm text-slate-900 dark:text-slate-100"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Ngành hàng (AI Playbook)
                </label>
                <select
                  value={industry}
                  onChange={(e) => setIndustry(e.target.value)}
                  className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm text-slate-900 dark:text-slate-100"
                >
                  {industries.map((ind) => (
                    <option key={ind.industry} value={ind.industry}>
                      {ind.display_name || ind.industry}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Mã định danh (Slug, tự sinh nếu để trống)
                </label>
                <input
                  type="text"
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  placeholder="vd: aomua_tiktok_official"
                  className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm text-slate-900 dark:text-slate-100 font-mono"
                />
              </div>
            </div>

            <div className="flex justify-between gap-2 pt-2">
              <Button variant="secondary" onClick={() => setStep(1)}>
                <ArrowLeft className="w-4 h-4" />
                <span>Quay lại</span>
              </Button>
              <Button
                variant="primary"
                disabled={!name.trim()}
                onClick={() => setStep(3)}
              >
                <span>Bước tiếp theo</span>
                <ArrowRight className="w-4 h-4" />
              </Button>
            </div>
          </div>
        )}

        {/* Step 3: Channel-specific Initialization */}
        {step === 3 && (
          <form onSubmit={handleSubmit} className="space-y-4">
            {shopType === 'offline_store' && (
              <div className="p-4 rounded-2xl border border-emerald-200 dark:border-emerald-800/70 bg-emerald-50/50 dark:bg-emerald-950/30 space-y-3">
                <div className="text-xs font-bold text-emerald-800 dark:text-emerald-300">
                  Khởi tạo chi nhánh & mã QR quầy thu ngân đầu tiên (tùy chọn)
                </div>
                <input
                  type="text"
                  value={initialBranchName}
                  onChange={(e) => setInitialBranchName(e.target.value)}
                  placeholder="Tên chi nhánh đầu tiên (VD: Chi nhánh Quận 1 - HCM)"
                  className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm"
                />
                <input
                  type="text"
                  value={initialBranchAddress}
                  onChange={(e) => setInitialBranchAddress(e.target.value)}
                  placeholder="Địa chỉ cửa hàng"
                  className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm"
                />
              </div>
            )}

            {shopType === 'website' && (
              <div className="p-4 rounded-2xl border border-violet-200 dark:border-violet-800/70 bg-violet-50/50 dark:bg-violet-950/30 space-y-3">
                <div className="text-xs font-bold text-violet-800 dark:text-violet-300">
                  Cấu hình nhanh Webhook nhận phản hồi cho Website riêng (tùy chọn)
                </div>
                <input
                  type="url"
                  value={replyWebhookUrl}
                  onChange={(e) => setReplyWebhookUrl(e.target.value)}
                  placeholder="https://tenmien-cuaban.vn/api/ecomreview/reply-webhook"
                  className="w-full h-10 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm font-mono"
                />
                <p className="text-[11px] text-slate-500">
                  Bạn cũng có thể cấu hình Pull URL, tạo Shop API Key và kiểm tra kết nối 2 chiều ngay trong Tổng quan sau khi tạo.
                </p>
              </div>
            )}

            {(shopType === 'shopee' || shopType === 'tiktok' || shopType === 'facebook') && (
              <div className="p-4 rounded-2xl border border-indigo-200 dark:border-indigo-800/70 bg-indigo-50/50 dark:bg-indigo-950/30 space-y-2 text-xs text-slate-700 dark:text-slate-200">
                <div className="font-bold text-indigo-800 dark:text-indigo-300 flex items-center gap-1.5">
                  <Sparkles className="w-4 h-4" />
                  <span>Không gian {typeMeta.label} đã sẵn sàng khởi tạo</span>
                </div>
                <ul className="list-disc pl-5 space-y-1 text-slate-600 dark:text-slate-300">
                  {shopType === 'facebook' ? (
                    <>
                      <li>Kết nối Fanpage ID + Access Token hoặc nhận sự kiện từ Facebook Webhook.</li>
                      <li>AI tự động phân loại bình luận Hỏi mua (Lead) vs Khiếu nại & đồng bộ Messenger 2 chiều.</li>
                      <li>Cho phép CSKH gửi Private Reply hoặc Ẩn bình luận trực tiếp.</li>
                    </>
                  ) : (
                    <>
                      <li>Đồng bộ đánh giá thật qua OAuth hoặc nhập tệp Excel/CSV xuất từ Kênh Người Bán.</li>
                      <li>Không cho phép nhập tay từng đánh giá để đảm bảo tính trung thực số liệu sàn.</li>
                      <li>AI soạn trả lời & đẩy trực tiếp phản hồi tuân thủ G1–G6 lên {typeMeta.label}.</li>
                    </>
                  )}
                </ul>
              </div>
            )}

            <div className="flex justify-between gap-2 pt-2">
              <Button variant="secondary" onClick={() => setStep(2)}>
                <ArrowLeft className="w-4 h-4" />
                <span>Quay lại</span>
              </Button>
              <Button type="submit" variant="primary" disabled={creating}>
                {creating ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>Đang khởi tạo...</span>
                  </>
                ) : (
                  <>
                    <CheckCircle2 className="w-4 h-4" />
                    <span>Hoàn tất & Vào gian hàng</span>
                  </>
                )}
              </Button>
            </div>
          </form>
        )}
      </div>
    </Modal>
  );
}

// CreBy: MenBoyBMN
