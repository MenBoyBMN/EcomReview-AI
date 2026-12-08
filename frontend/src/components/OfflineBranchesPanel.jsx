import React, { useCallback, useEffect, useState } from 'react';
import {
  Store,
  QrCode,
  Plus,
  Trash2,
  Copy,
  Check,
  Download,
  Loader2,
  Power,
} from 'lucide-react';
import { api } from '../api/client';
import { Card, Button, Badge, Modal } from './ui';

export default function OfflineBranchesPanel({
  scenarioTag,
  branchComparison = [],
  onChanged,
  showToast,
}) {
  const [branches, setBranches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [branchName, setBranchName] = useState('');
  const [address, setAddress] = useState('');
  const [creating, setCreating] = useState(false);

  const [qrModal, setQrModal] = useState({ open: false, branch: null, svg: '' });
  const [copiedToken, setCopiedToken] = useState('');

  const loadBranches = useCallback(async () => {
    if (!scenarioTag) return;
    try {
      setLoading(true);
      const res = await api.getOfflineBranches(scenarioTag);
      setBranches(res.branches || []);
    } catch (err) {
      showToast?.(err.message || 'Không thể tải danh sách chi nhánh.', 'error');
    } finally {
      setLoading(false);
    }
  }, [scenarioTag, showToast]);

  useEffect(() => {
    loadBranches();
  }, [loadBranches]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!branchName.trim()) return;
    try {
      setCreating(true);
      await api.createOfflineBranch(scenarioTag, {
        branch_name: branchName.trim(),
        address: address.trim(),
      });
      setBranchName('');
      setAddress('');
      showToast?.('Đã tạo chi nhánh & mã QR quầy thu ngân mới.', 'success');
      loadBranches();
      onChanged?.();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo chi nhánh.', 'error');
    } finally {
      setCreating(false);
    }
  };

  const handleOpenQr = async (branch) => {
    try {
      const svg = await api.getOfflineBranchQrSvg(scenarioTag, branch.id);
      setQrModal({ open: true, branch, svg });
    } catch (err) {
      showToast?.(err.message || 'Không thể tải ảnh QR SVG.', 'error');
    }
  };

  const handleDownloadSvg = () => {
    if (!qrModal.svg || !qrModal.branch) return;
    const blob = new Blob([qrModal.svg], { type: 'image/svg+xml' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `qr_${scenarioTag}_${qrModal.branch.id}.svg`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => window.URL.revokeObjectURL(url), 5000);
  };

  const copyFeedbackLink = (token) => {
    const url = `${window.location.origin}/feedback/${token}`;
    navigator.clipboard?.writeText(url);
    setCopiedToken(token);
    showToast?.('Đã sao chép đường dẫn form góp ý QR.', 'success');
    setTimeout(() => setCopiedToken(''), 1500);
  };

  const statsById = Object.fromEntries(
    (branchComparison || []).map((b) => [Number(b.branch_id), b])
  );

  return (
    <Card className="space-y-4">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-emerald-600 text-white flex items-center justify-center">
            <Store className="w-4 h-4" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white">
              Quản lý Chi nhánh & Mã QR góp ý tại quầy
            </h3>
            <p className="text-xs text-slate-500">
              In mã QR đặt tại từng cửa hàng để khách quét đánh giá trực tiếp (hoặc nhập từ tệp Excel/CSV theo chi nhánh).
            </p>
          </div>
        </div>
      </div>

      {/* Add branch form */}
      <form onSubmit={handleCreate} className="grid grid-cols-1 sm:grid-cols-12 gap-2">
        <input
          type="text"
          required
          value={branchName}
          onChange={(e) => setBranchName(e.target.value)}
          placeholder="Tên chi nhánh mới (VD: Chi nhánh Cầu Giấy)"
          className="sm:col-span-5 h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
        />
        <input
          type="text"
          value={address}
          onChange={(e) => setAddress(e.target.value)}
          placeholder="Địa chỉ cửa hàng (tùy chọn)"
          className="sm:col-span-5 h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
        />
        <Button type="submit" size="sm" variant="primary" disabled={creating} className="sm:col-span-2">
          {creating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
          <span>Thêm chi nhánh</span>
        </Button>
      </form>

      {loading ? (
        <div className="py-5 text-center text-xs text-slate-400">Đang tải chi nhánh...</div>
      ) : branches.length === 0 ? (
        <div className="py-5 text-center text-xs text-slate-400">
          Chưa có chi nhánh nào. Tạo chi nhánh đầu tiên để lấy mã QR thu thập phản hồi tại quầy.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-slate-500">
                <th className="py-2 pr-3 font-semibold">Chi nhánh</th>
                <th className="py-2 px-3 font-semibold text-right">Số góp ý</th>
                <th className="py-2 px-3 font-semibold text-right">Điểm TB</th>
                <th className="py-2 px-3 font-semibold text-right">Tỷ lệ chê</th>
                <th className="py-2 px-3 font-semibold">Trạng thái QR</th>
                <th className="py-2 pl-3 font-semibold text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
              {branches.map((b) => {
                const st = statsById[Number(b.id)] || {};
                return (
                  <tr key={b.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-2.5 pr-3">
                      <div className="font-semibold text-slate-900 dark:text-white">{b.name}</div>
                      {b.address && <div className="text-[11px] text-slate-400">{b.address}</div>}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-nums font-medium">
                      {st.total_reviews ?? 0}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-nums">
                      {st.avg_rating !== null && st.avg_rating !== undefined ? `${st.avg_rating}★` : '—'}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-nums">
                      <span className={Number(st.neg_pct || 0) >= 20 ? 'text-rose-600 font-bold' : ''}>
                        {st.neg_pct ?? 0}%
                      </span>
                    </td>
                    <td className="py-2.5 px-3">
                      <Badge tone={b.is_active ? 'success' : 'neutral'}>
                        {b.is_active ? 'Đang mở QR' : 'Tạm tắt'}
                      </Badge>
                    </td>
                    <td className="py-2.5 pl-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <Button size="sm" variant="primary" onClick={() => handleOpenQr(b)}>
                          <QrCode className="w-3.5 h-3.5" />
                          <span>Mã QR</span>
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => copyFeedbackLink(b.qr_token)}>
                          {copiedToken === b.qr_token ? (
                            <Check className="w-3.5 h-3.5 text-emerald-600" />
                          ) : (
                            <Copy className="w-3.5 h-3.5" />
                          )}
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={async () => {
                            await api.updateOfflineBranch(scenarioTag, b.id, {
                              is_active: !b.is_active,
                            });
                            loadBranches();
                          }}
                          title="Bật/Tắt QR"
                        >
                          <Power className="w-3.5 h-3.5" />
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={async () => {
                            await api.deleteOfflineBranch(scenarioTag, b.id);
                            showToast?.('Đã xóa chi nhánh.', 'info');
                            loadBranches();
                            onChanged?.();
                          }}
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <Modal
        isOpen={qrModal.open}
        onClose={() => setQrModal({ open: false, branch: null, svg: '' })}
        title={`Mã QR Góp Ý — ${qrModal.branch?.name || ''}`}
        subtitle="Đặt tại quầy thu ngân hoặc in lên hóa đơn để khách hàng quét đánh giá tức thì"
        maxWidth="max-w-md"
      >
        <div className="space-y-4 text-center">
          <div
            className="mx-auto w-56 h-56 p-3 bg-white rounded-2xl border border-slate-200 flex items-center justify-center [&>svg]:w-full [&>svg]:h-full"
            dangerouslySetInnerHTML={{ __html: qrModal.svg }}
          />
          <div className="text-[11px] font-mono text-slate-500 break-all bg-slate-50 dark:bg-slate-800 p-2 rounded-xl">
            {`${window.location.origin}/feedback/${qrModal.branch?.qr_token || ''}`}
          </div>
          <div className="flex items-center justify-center gap-2">
            <Button variant="secondary" onClick={() => copyFeedbackLink(qrModal.branch?.qr_token)}>
              <Copy className="w-4 h-4" />
              <span>Copy Link Form</span>
            </Button>
            <Button variant="primary" onClick={handleDownloadSvg}>
              <Download className="w-4 h-4" />
              <span>Tải ảnh SVG</span>
            </Button>
          </div>
        </div>
      </Modal>
    </Card>
  );
}

// CreBy: MenBoyBMN
