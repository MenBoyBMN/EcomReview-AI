import React, { useEffect, useState } from 'react';
import { UploadCloud, Sparkles, ShieldCheck, FileSpreadsheet, Loader2, Download } from 'lucide-react';
import { api } from '../api/client';
import { getShopTypeMeta } from '../constants/taxonomy';
import { Modal, Button } from './ui';
import ShopTypeIcon from './ShopTypeIcon';

const METHOD_LABELS = {
  auto: 'Tự động',
  b1_rule: 'Bộ từ điển tiếng Việt',
  a1_gemini_v2: 'AI Gemini Flash',
  a1_ollama: 'AI Local Ollama',
};

const methodLabel = (key) => METHOD_LABELS[String(key || '').replace('+b1_fallback', '')] || key;

/** Build a short Vietnamese sentence telling which analysis engine actually ran. */
function describeMethodUsed(res) {
  const breakdown = Object.entries(res?.analyzer_breakdown || {});
  const used = breakdown.length
    ? breakdown.map(([k, n]) => (breakdown.length > 1 ? `${methodLabel(k)} (${n})` : methodLabel(k))).join(', ')
    : methodLabel(res?.analyzer_method);
  let msg = `Phương thức đã dùng: ${used}.`;
  if (res?.fallback_triggered) {
    const reasons = (res.switch_reasons || [])
      .slice(0, 2)
      .map((r) => r.replace(/^(\w+):/, (_, k) => `${methodLabel(k)}:`))
      .join('; ');
    msg += ` Đã tự chuyển dự phòng${reasons ? ` (${reasons})` : ''}.`;
  }
  return msg;
}

export default function UploadModal({
  isOpen,
  onClose,
  scenarioTag,
  shopInfo,
  onSuccess,
  showToast,
}) {
  const defaultShopName = (shopInfo?.name || scenarioTag || '').trim();
  const shopType = String(shopInfo?.shop_type || shopInfo?.platforms?.[0] || 'shopee').toLowerCase();
  const typeMeta = getShopTypeMeta(shopType);
  const allowManual = Boolean(typeMeta.allowManualEntry);
  const [uploadTab, setUploadTab] = useState(allowManual ? 'single' : 'file'); // 'single' | 'file'
  const [platform, setPlatform] = useState(shopType);
  const [branchName, setBranchName] = useState('');
  const [branches, setBranches] = useState([]);
  const [preset, setPreset] = useState('generic');
  const [shop, setShop] = useState(defaultShopName);
  const [product, setProduct] = useState('');
  const [rating, setRating] = useState('4');
  const [reviewId, setReviewId] = useState(
    () => `usr_${Math.floor(1000 + Math.random() * 9000)}`
  );
  const [text, setText] = useState('');
  const [analyzerMethod, setAnalyzerMethod] = useState('auto');
  const [selectedFile, setSelectedFile] = useState(null);
  const [isDragging, setIsDragging] = useState(false);
  const [uploadReport, setUploadReport] = useState(null);
  const [jobProgress, setJobProgress] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setPlatform(shopType);
      setUploadTab(allowManual ? 'single' : 'file');
      setPreset(shopType === 'facebook' ? 'facebook_export' : 'generic');
      setShop(defaultShopName);
      setProduct('');
      setBranchName('');
      setText('');
      setReviewId(`usr_${Math.floor(1000 + Math.random() * 9000)}`);
      setUploadReport(null);
      setJobProgress(null);
      setSelectedFile(null);
      if (shopType === 'offline_store' && scenarioTag) {
        api
          .getOfflineBranches(scenarioTag)
          .then((res) => setBranches(res?.branches || []))
          .catch(() => setBranches([]));
      } else {
        setBranches([]);
      }
    }
  }, [isOpen, defaultShopName, shopType, allowManual, scenarioTag]);

  const availablePresets =
    shopType === 'facebook'
      ? [
          { preset: 'facebook_export', label: 'Facebook / Pancake Export' },
          { preset: 'generic', label: 'Mẫu chuẩn CSV / Excel' },
        ]
      : [{ preset: 'generic', label: `Mẫu chuẩn CSV / Excel (${typeMeta.label})` }];

  const handleFilePick = (file) => {
    if (!file) return;
    const lower = (file.name || '').toLowerCase();
    if (!lower.endsWith('.csv') && !lower.endsWith('.xlsx')) {
      showToast('Chỉ hỗ trợ tệp định dạng .csv hoặc .xlsx.', 'error');
      return;
    }
    setSelectedFile(file);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      setUploadReport(null);

      if (uploadTab === 'file') {
        if (!selectedFile) {
          showToast('Vui lòng chọn tệp .csv hoặc .xlsx để tải lên.', 'error');
          return;
        }
        const formData = new FormData();
        formData.append('file', selectedFile);
        formData.append('scenario_tag', scenarioTag);
        formData.append('analyzer_method', analyzerMethod);
        formData.append('platform', platform);
        formData.append('preset', preset);
        formData.append('shop', shop.trim() || defaultShopName);
        formData.append('product', product.trim());
        formData.append('async_mode', 'true');

        const res = await api.uploadReviewFile(formData);
        let finalRes = res;

        if (res.status === 'running' && res.job_id) {
          setJobProgress({ processed: 0, total: res.valid_count || 0 });
          for (let attempt = 0; attempt < 240; attempt += 1) {
            await new Promise((r) => setTimeout(r, 1500));
            const jobRes = await api.getJobStatus(res.job_id);
            const det = jobRes.details || {};
            setJobProgress({
              processed: det.processed_count || 0,
              total: det.total_count || res.valid_count || 0,
            });
            if (jobRes.status === 'completed') {
              finalRes = {
                ...res,
                inserted_count: det.inserted_count ?? det.processed_count ?? res.valid_count ?? 0,
                analyzer_method: det.analyzer_method ?? res.analyzer_method,
                fallback_triggered: det.fallback_triggered ?? false,
                analyzer_breakdown: det.analyzer_breakdown ?? {},
                switch_reasons: det.switch_reasons ?? [],
                status: 'completed',
              };
              break;
            }
            if (jobRes.status === 'failed') {
              throw new Error(det.error || 'Tác vụ phân tích nền thất bại.');
            }
          }
        }

        setUploadReport(finalRes);
        setJobProgress(null);
        showToast(
          `Đã nạp ${finalRes.inserted_count} đánh giá từ tệp` +
            (finalRes.skipped_count > 0 ? ` (bỏ qua ${finalRes.skipped_count} dòng lỗi)` : '') +
            `. ${describeMethodUsed(finalRes)}`,
          'success'
        );
        setSelectedFile(null);
        onSuccess();
        if (!finalRes.skipped_count) onClose();
        return;
      }

      if (!text.trim()) return;
      const payload = {
        scenario_tag: scenarioTag,
        analyzer_method: analyzerMethod,
        manual_entry: true,
        reviews: [
          {
            review_id: reviewId.trim() || `usr_${Date.now()}`,
            platform: shopType,
            shop: shop.trim() || defaultShopName,
            product: product.trim(),
            branch_name: shopType === 'offline_store' && branchName ? branchName : null,
            source: 'manual',
            rating: rating === '' ? null : Number(rating),
            text: text.trim(),
            created_at: new Date().toISOString().slice(0, 10),
          },
        ],
      };

      const res = await api.uploadReviews(payload);
      showToast(
        `Đã thêm và phân tích thành công ${res.inserted_count} đánh giá mới. ${describeMethodUsed(res)}`,
        'success'
      );
      setReviewId(`usr_${Math.floor(1000 + Math.random() * 9000)}`);
      onSuccess();
      onClose();
    } catch (err) {
      showToast(err.message || 'Không thể thêm đánh giá mới', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      icon={UploadCloud}
      title="Thêm đánh giá khách hàng mới"
      subtitle={`Dữ liệu sẽ được lưu vào bộ kịch bản ${scenarioTag}`}
      maxWidth="max-w-xl"
      footer={
        <div className="w-full flex items-center justify-end gap-2">
          <Button type="button" variant="secondary" size="md" onClick={onClose}>
            Hủy
          </Button>
          <Button
            type="submit"
            form="upload-review-form"
            variant="primary"
            size="md"
            disabled={submitting}
          >
            {submitting ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Sparkles className="w-4 h-4" />
            )}
            <span>
              {submitting
                ? 'Đang lưu & phân tích...'
                : uploadTab === 'file'
                ? 'Tải lên & phân tích hàng loạt'
                : 'Thêm & phân tích ngay'}
            </span>
          </Button>
        </div>
      }
    >
      <form id="upload-review-form" onSubmit={handleSubmit} className="space-y-3.5 text-sm">
        {allowManual ? (
          <div className="grid grid-cols-2 gap-2 p-1 rounded-xl bg-slate-100 dark:bg-slate-800/80">
            <button
              type="button"
              onClick={() => setUploadTab('single')}
              className={`py-2 px-3 rounded-lg text-xs font-semibold transition ${
                uploadTab === 'single'
                  ? 'bg-white dark:bg-slate-900 text-indigo-600 dark:text-indigo-400 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400'
              }`}
            >
              Nhập 1 phản hồi
            </button>
            <button
              type="button"
              onClick={() => setUploadTab('file')}
              className={`py-2 px-3 rounded-lg text-xs font-semibold transition flex items-center justify-center gap-1.5 ${
                uploadTab === 'file'
                  ? 'bg-white dark:bg-slate-900 text-indigo-600 dark:text-indigo-400 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400'
              }`}
            >
              <FileSpreadsheet className="w-3.5 h-3.5" />
              <span>Tải file CSV / Excel</span>
            </button>
          </div>
        ) : (
          <div className="p-3 rounded-xl bg-amber-50/80 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/60 text-xs text-amber-800 dark:text-amber-300">
            Gian hàng <strong>{typeMeta.label}</strong> không cho phép nhập thủ công từng đánh giá — vui lòng nhập qua tệp Excel/CSV hoặc đồng bộ kênh chính thức.
          </div>
        )}

        <div className="px-3 py-2.5 rounded-xl bg-indigo-50/70 dark:bg-indigo-950/30 border border-indigo-200/80 dark:border-indigo-800/60 flex items-start gap-2.5 text-xs text-indigo-800 dark:text-indigo-300 leading-relaxed">
          <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5 text-indigo-600" />
          <span>
            Hệ thống sẽ tự động ẩn số điện thoại / email cá nhân, chuẩn hóa từ viết tắt tiếng Việt và bóc tách cảm xúc theo 8 khía cạnh.
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Tên gian hàng (Shop)
            </label>
            <input
              type="text"
              value={shop}
              onChange={(e) => setShop(e.target.value)}
              placeholder="VD: Tên gian hàng của bạn"
              className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Mã / Tên sản phẩm
            </label>
            <input
              type="text"
              value={product}
              onChange={(e) => setProduct(e.target.value)}
              placeholder={
                uploadTab === 'file'
                  ? 'Tùy chọn (nếu file đã có cột sản phẩm)'
                  : 'VD: Tên hoặc mã sản phẩm'
              }
              className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
            />
          </div>
        </div>

        {uploadTab === 'file' ? (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Kênh cố định của Gian hàng
                </label>
                <div className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800/70 flex items-center gap-2 font-semibold text-slate-700 dark:text-slate-200">
                  <ShopTypeIcon shopType={shopType} size="sm" />
                  <span className="truncate">{typeMeta.label}</span>
                </div>
              </div>
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Phương thức phân tích
                </label>
                <select
                  value={analyzerMethod}
                  onChange={(e) => setAnalyzerMethod(e.target.value)}
                  className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                >
                  <option value="auto">Tự động (khuyến nghị)</option>
                  <option value="b1_rule">Bộ từ điển tiếng Việt (Tức thì)</option>
                  <option value="a1_gemini_v2">AI Gemini Flash</option>
                  <option value="a1_ollama">AI Local Ollama (qwen3:4b)</option>
                </select>
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/90 dark:border-slate-700/80 space-y-2">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Mẫu định dạng &amp; Tệp mẫu tham khảo
                </label>
                <span className="text-[11px] text-slate-400">Định dạng CSV chuẩn UTF-8</span>
              </div>
              <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                <select
                  value={preset}
                  onChange={(e) => setPreset(e.target.value)}
                  className="flex-1 min-w-0 h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
                >
                  {availablePresets.map((p) => (
                    <option key={p.preset} value={p.preset}>
                      {p.label}
                    </option>
                  ))}
                </select>
                <a
                  href={api.getImportTemplateUrl(preset)}
                  download
                  title="Tải tệp CSV mẫu theo định dạng này"
                  className="h-9 px-3.5 rounded-xl border border-indigo-200 dark:border-indigo-700 bg-indigo-50/70 dark:bg-indigo-950/40 hover:bg-indigo-100 dark:hover:bg-indigo-900/50 text-xs font-semibold text-indigo-700 dark:text-indigo-300 inline-flex items-center justify-center gap-1.5 shrink-0 transition"
                >
                  <Download className="w-3.5 h-3.5 shrink-0" />
                  <span>Tải file mẫu CSV</span>
                </a>
              </div>
            </div>

            <label
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragging(false);
                handleFilePick(e.dataTransfer?.files?.[0]);
              }}
              className={`flex flex-col items-center justify-center p-4 rounded-xl border-2 border-dashed cursor-pointer transition ${
                isDragging
                  ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-950/40'
                  : 'border-slate-300 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/40 hover:border-indigo-400'
              }`}
            >
              <FileSpreadsheet className="w-7 h-7 text-indigo-500 mb-1.5" />
              <span className="text-xs font-semibold text-slate-700 dark:text-slate-200 text-center">
                {selectedFile
                  ? selectedFile.name
                  : 'Kéo-thả hoặc bấm chọn tệp .csv / .xlsx (tối đa 5 MB, 1000 dòng)'}
              </span>
              <span className="text-[11px] text-slate-400 mt-1 text-center">
                Hỗ trợ cột: review_id / mã đơn hàng, rating / số sao, text / bình luận
              </span>
              <input
                type="file"
                accept=".csv,.xlsx"
                className="hidden"
                onChange={(e) => {
                  handleFilePick(e.target.files?.[0]);
                  e.target.value = '';
                }}
              />
            </label>

            {jobProgress && (
              <div className="p-3 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800 text-xs text-indigo-800 dark:text-indigo-200 space-y-1.5">
                <div className="flex items-center justify-between font-semibold">
                  <span>Đang phân tích nền (không làm nghẽn trình duyệt)...</span>
                  <span className="tabular-nums">
                    {jobProgress.processed} / {jobProgress.total}
                  </span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-indigo-200/70 dark:bg-indigo-900 overflow-hidden">
                  <div
                    className="h-full bg-indigo-600 transition-all duration-300"
                    style={{
                      width: `${
                        jobProgress.total > 0
                          ? Math.min(100, Math.round((jobProgress.processed / jobProgress.total) * 100))
                          : 10
                      }%`,
                    }}
                  />
                </div>
              </div>
            )}

            {uploadReport && uploadReport.skipped_count > 0 && (
              <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 text-xs text-amber-800 dark:text-amber-300 space-y-1">
                <div className="font-semibold">
                  Đã nạp {uploadReport.inserted_count} dòng • Bỏ qua {uploadReport.skipped_count} dòng lỗi:
                </div>
                <ul className="list-disc pl-4 space-y-0.5 max-h-24 overflow-y-auto">
                  {uploadReport.skipped_rows?.map((sr, i) => (
                    <li key={i}>
                      Dòng {sr.row}: {sr.reason}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  {shopType === 'offline_store' ? 'Chi nhánh cửa hàng' : 'Kênh phản hồi cố định'}
                </label>
                {shopType === 'offline_store' ? (
                  <select
                    value={branchName}
                    onChange={(e) => setBranchName(e.target.value)}
                    className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                  >
                    <option value="">-- Chọn chi nhánh --</option>
                    {branches.map((b) => (
                      <option key={b.id} value={b.name}>
                        {b.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800/70 flex items-center gap-2 font-semibold text-slate-700 dark:text-slate-200">
                    <ShopTypeIcon shopType={shopType} size="sm" />
                    <span className="truncate">{typeMeta.label}</span>
                  </div>
                )}
              </div>

              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Điểm đánh giá
                </label>
                <select
                  value={rating}
                  onChange={(e) => setRating(e.target.value)}
                  className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                >
                  <option value="5">5 sao ★★★★★</option>
                  <option value="4">4 sao ★★★★</option>
                  <option value="3">3 sao ★★★</option>
                  <option value="2">2 sao ★★</option>
                  <option value="1">1 sao ★</option>
                  <option value="">Không kèm số sao (Bình luận / Inbox)</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Mã đánh giá
                </label>
                <input
                  type="text"
                  required
                  value={reviewId}
                  onChange={(e) => setReviewId(e.target.value)}
                  className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 font-mono"
                />
              </div>

              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Phương thức phân tích
                </label>
                <select
                  value={analyzerMethod}
                  onChange={(e) => setAnalyzerMethod(e.target.value)}
                  className="w-full h-9 px-3 text-xs sm:text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800"
                >
                  <option value="auto">Tự động (khuyến nghị)</option>
                  <option value="b1_rule">Bộ từ điển tiếng Việt (Tức thì)</option>
                  <option value="a1_gemini_v2">AI Gemini Flash</option>
                  <option value="a1_ollama">AI Local Ollama (qwen3:4b)</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                Nội dung bình luận của khách hàng
              </label>
              <textarea
                rows={3}
                required
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Nhập nội dung đánh giá hoặc tin nhắn tiếng Việt của khách hàng..."
                className="w-full p-3 text-sm rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 leading-relaxed"
              />
            </div>
          </div>
        )}
      </form>
    </Modal>
  );
}

// CreBy: MenBoyBMN
