import React, { useCallback, useEffect, useState } from 'react';
import {
  Globe,
  KeyRound,
  Copy,
  Check,
  RefreshCw,
  Send,
  DownloadCloud,
  Plus,
  Trash2,
  Loader2,
  CheckCircle2,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import { Card, Button, Badge, PasswordInput } from './ui';

export default function WebsiteBridgePanel({ scenarioTag, showToast }) {
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState(null);
  const [apiKeys, setApiKeys] = useState([]);
  const [deliveryLogs, setDeliveryLogs] = useState([]);

  const [pullUrl, setPullUrl] = useState('');
  const [pullAuthHeader, setPullAuthHeader] = useState('');
  const [replyWebhookUrl, setReplyWebhookUrl] = useState('');
  const [replyWebhookSecret, setReplyWebhookSecret] = useState('');
  const [autoPushReply, setAutoPushReply] = useState(true);
  const [revealedSecret, setRevealedSecret] = useState('');
  const [newKeyName, setNewKeyName] = useState('Web Server Key');
  const [revealedApiKey, setRevealedApiKey] = useState('');
  const [copiedId, setCopiedId] = useState('');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [pulling, setPulling] = useState(false);
  const [retryingLogId, setRetryingLogId] = useState(null);

  const loadBridgeData = useCallback(async () => {
    if (!scenarioTag) return;
    try {
      setLoading(true);
      const [cfgRes, keysRes, logsRes] = await Promise.all([
        api.getWebsiteBridge(scenarioTag),
        api.getShopApiKeys(scenarioTag).catch(() => ({ api_keys: [] })),
        api.getWebsiteDeliveryLogs(scenarioTag).catch(() => ({ logs: [] })),
      ]);
      setConfig(cfgRes);
      setPullUrl(cfgRes.pull_url || '');
      setReplyWebhookUrl(cfgRes.reply_webhook_url || '');
      setAutoPushReply(cfgRes.auto_push_reply !== false);
      setApiKeys(keysRes.api_keys || []);
      setDeliveryLogs(logsRes.logs || []);
    } catch (err) {
      showToast?.(err.message || 'Không thể tải cấu hình Website Bridge.', 'error');
    } finally {
      setLoading(false);
    }
  }, [scenarioTag, showToast]);

  useEffect(() => {
    loadBridgeData();
  }, [loadBridgeData]);

  const copyText = (id, text) => {
    navigator.clipboard?.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(''), 1500);
  };

  const handleSave = async (regenerateSecret = false) => {
    try {
      setSaving(true);
      const payload = {
        pull_url: pullUrl.trim(),
        reply_webhook_url: replyWebhookUrl.trim(),
        auto_push_reply: autoPushReply,
        regenerate_secret: regenerateSecret,
      };
      if (pullAuthHeader.trim()) payload.pull_auth_header = pullAuthHeader.trim();
      if (!regenerateSecret && replyWebhookSecret.trim()) {
        payload.reply_webhook_secret = replyWebhookSecret.trim();
      }
      const saved = await api.updateWebsiteBridge(scenarioTag, payload);
      if (saved.new_webhook_secret) {
        setRevealedSecret(saved.new_webhook_secret);
      }
      setPullAuthHeader('');
      setReplyWebhookSecret('');
      showToast?.('Đã lưu cấu hình Cầu REST API Website.', 'success');
      loadBridgeData();
    } catch (err) {
      showToast?.(err.message || 'Lưu cấu hình thất bại.', 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async () => {
    try {
      setTesting(true);
      const res = await api.testWebsiteBridge(scenarioTag, {
        test_pull: Boolean(pullUrl.trim()),
        test_webhook: Boolean(replyWebhookUrl.trim()),
      });
      const parts = [];
      if (res.pull_test) {
        parts.push(`Pull API: ${res.pull_test.ok ? `OK (${res.pull_test.http_status})` : res.pull_test.error}`);
      }
      if (res.webhook_test) {
        parts.push(
          `Reply Webhook: ${res.webhook_test.ok ? `OK (${res.webhook_test.http_status})` : res.webhook_test.error}`
        );
      }
      showToast?.(parts.join(' • ') || 'Đã kiểm tra kết nối.', 'info');
    } catch (err) {
      showToast?.(err.message || 'Kiểm tra kết nối thất bại.', 'error');
    } finally {
      setTesting(false);
    }
  };

  const handlePullNow = async () => {
    try {
      setPulling(true);
      const res = await api.pullWebsiteBridgeReviews(scenarioTag, 'auto');
      showToast?.(`Đã kéo ${res.pulled_count || 0} đánh giá từ Website (thêm mới ${res.inserted_count || 0}).`, 'success');
      loadBridgeData();
    } catch (err) {
      showToast?.(err.message || 'Kéo dữ liệu thất bại.', 'error');
    } finally {
      setPulling(false);
    }
  };

  const handleCreateApiKey = async () => {
    try {
      const created = await api.createShopApiKey(scenarioTag, {
        name: newKeyName.trim() || 'Website Bridge Key',
        role: 'owner',
        scopes: ['ingest', 'read', 'reply'],
      });
      setRevealedApiKey(created.api_key || '');
      showToast?.('Đã tạo API Key mới cho Website Bridge.', 'success');
      loadBridgeData();
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo API Key.', 'error');
    }
  };

  const handleRetryLog = async (logId) => {
    try {
      setRetryingLogId(logId);
      const res = await api.retryWebsiteDeliveryLog(scenarioTag, logId);
      showToast?.(
        res.status === 'SENT' ? 'Đã gửi lại webhook thành công!' : 'Gửi lại vẫn lỗi, vui lòng kiểm tra log.',
        res.status === 'SENT' ? 'success' : 'error'
      );
      loadBridgeData();
    } catch (err) {
      showToast?.(err.message || 'Retry thất bại.', 'error');
    } finally {
      setRetryingLogId(null);
    }
  };

  if (loading && !config) {
    return (
      <Card>
        <div className="py-6 text-center text-xs text-slate-400">Đang tải cấu hình Website REST Bridge...</div>
      </Card>
    );
  }

  const pushEndpoint = config?.bridge_endpoints?.push_reviews || `/api/v1/bridge/${scenarioTag}/reviews`;
  const pullRepliesEndpoint = config?.bridge_endpoints?.pull_replies || `/api/v1/bridge/${scenarioTag}/replies`;

  return (
    <div className="space-y-4">
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-violet-600 text-white flex items-center justify-center">
              <Globe className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Cầu nối REST API 2 chiều & Webhook (Website riêng)
              </h3>
              <p className="text-xs text-slate-500">
                Website của bạn đẩy đánh giá vào hệ thống qua API Key, và nhận phản hồi CSKH tự động qua Reply Webhook (ký HMAC-SHA256).
              </p>
            </div>
          </div>
          <Badge tone={config?.last_pull_status?.startsWith('OK') ? 'success' : 'neutral'}>
            Pull gần nhất: {config?.last_pull_status || 'NEVER'}
          </Badge>
        </div>

        {/* Developer Endpoints */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200/80 dark:border-slate-700">
          {[
            { id: 'push', label: 'POST Đẩy đánh giá từ Web vào AI', url: pushEndpoint },
            { id: 'pull', label: 'GET Kéo các phản hồi CSKH đã gửi (SENT)', url: pullRepliesEndpoint },
          ].map((ep) => (
            <div key={ep.id} className="space-y-1">
              <div className="text-[11px] font-semibold text-slate-500">{ep.label}</div>
              <div className="flex items-center gap-1.5">
                <code className="flex-1 text-xs bg-white dark:bg-slate-900 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 truncate">
                  {ep.url}
                </code>
                <Button size="sm" variant="secondary" onClick={() => copyText(ep.id, ep.url)}>
                  {copiedId === ep.id ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                </Button>
              </div>
            </div>
          ))}
        </div>

        {/* Outbound Callback + Inbound Pull Config */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              URL kéo đánh giá từ Website (Pull JSON - tùy chọn)
            </label>
            <input
              type="url"
              value={pullUrl}
              onChange={(e) => setPullUrl(e.target.value)}
              placeholder="https://web-cuaban.vn/api/reviews"
              className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
            />
            <PasswordInput
              value={pullAuthHeader}
              onChange={(e) => setPullAuthHeader(e.target.value)}
              placeholder={
                config?.pull_headers_configured
                  ? 'Header Authorization đã mã hóa (nhập mới để ghi đè)'
                  : 'Authorization header (VD: Bearer token...)'
              }
              className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              Reply Webhook URL (Nhận câu trả lời CSKH từ EcomReview)
            </label>
            <input
              type="url"
              value={replyWebhookUrl}
              onChange={(e) => setReplyWebhookUrl(e.target.value)}
              placeholder="https://web-cuaban.vn/api/ecomreview/reply-callback"
              className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
            />
            <div className="flex items-center gap-2">
              <PasswordInput
                wrapperClassName="flex-1"
                value={replyWebhookSecret}
                onChange={(e) => setReplyWebhookSecret(e.target.value)}
                placeholder={
                  config?.reply_webhook_secret_configured
                    ? 'HMAC Secret đã lưu an toàn (để trống nếu giữ nguyên)'
                    : 'HMAC Secret để xác thực X-EcomReview-Signature'
                }
                className="w-full h-9 px-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
              />
              <Button size="sm" variant="secondary" onClick={() => handleSave(true)} disabled={saving}>
                Tạo Secret mới
              </Button>
            </div>
          </div>
        </div>

        {revealedSecret && (
          <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-xs flex items-center justify-between gap-2">
            <span>
              <strong>HMAC Secret mới (lưu lại ngay):</strong>{' '}
              <code className="font-mono">{revealedSecret}</code>
            </span>
            <Button size="sm" variant="secondary" onClick={() => copyText('whsec', revealedSecret)}>
              {copiedId === 'whsec' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
            </Button>
          </div>
        )}

        <div className="flex items-center justify-between gap-3 flex-wrap pt-1">
          <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 dark:text-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={autoPushReply}
              onChange={(e) => setAutoPushReply(e.target.checked)}
              className="rounded border-slate-300"
            />
            <span>Tự động bắn Webhook ngay khi CSKH bấm &quot;Gửi phản hồi (SENT)&quot;</span>
          </label>
          <div className="flex items-center gap-2 flex-wrap">
            <Button size="sm" variant="secondary" onClick={handleTest} disabled={testing}>
              {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
              <span>Kiểm tra 2 chiều</span>
            </Button>
            {pullUrl.trim() && (
              <Button size="sm" variant="secondary" onClick={handlePullNow} disabled={pulling}>
                {pulling ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <DownloadCloud className="w-3.5 h-3.5" />}
                <span>Kéo đánh giá ngay</span>
              </Button>
            )}
            <Button size="sm" variant="primary" onClick={() => handleSave(false)} disabled={saving}>
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
              <span>Lưu cấu hình</span>
            </Button>
          </div>
        </div>
      </Card>

      {/* Shop API Keys + Webhook Delivery Logs */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="text-xs font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
              <KeyRound className="w-4 h-4 text-violet-600" />
              <span>API Keys cho Website Bridge ({apiKeys.length})</span>
            </div>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                value={newKeyName}
                onChange={(e) => setNewKeyName(e.target.value)}
                className="h-8 w-36 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
              />
              <Button size="sm" variant="primary" onClick={handleCreateApiKey}>
                <Plus className="w-3.5 h-3.5" />
                <span>Tạo Key</span>
              </Button>
            </div>
          </div>

          {revealedApiKey && (
            <div className="p-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-xs flex items-center justify-between gap-2">
              <code className="truncate font-mono">{revealedApiKey}</code>
              <Button size="sm" variant="secondary" onClick={() => copyText('apikey', revealedApiKey)}>
                <Copy className="w-3.5 h-3.5" />
              </Button>
            </div>
          )}

          <div className="space-y-2 max-h-48 overflow-y-auto">
            {apiKeys.length === 0 ? (
              <div className="text-xs text-slate-400 py-3">Chưa có API Key riêng cho Website.</div>
            ) : (
              apiKeys.map((k) => (
                <div
                  key={k.id}
                  className="flex items-center justify-between gap-2 p-2.5 rounded-xl border border-slate-100 dark:border-slate-800 text-xs"
                >
                  <div>
                    <div className="font-semibold text-slate-800 dark:text-slate-200">{k.name}</div>
                    <div className="text-[11px] font-mono text-slate-400">{k.key_prefix}***</div>
                  </div>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={async () => {
                      await api.revokeShopApiKey(scenarioTag, k.id);
                      showToast?.('Đã thu hồi API Key.', 'info');
                      loadBridgeData();
                    }}
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </Button>
                </div>
              ))
            )}
          </div>
        </Card>

        <Card className="space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-slate-900 dark:text-white">
              Nhật ký đẩy trả lời về Website ({deliveryLogs.length})
            </span>
            <Button size="sm" variant="ghost" onClick={loadBridgeData}>
              <RefreshCw className="w-3.5 h-3.5" />
            </Button>
          </div>
          <div className="space-y-2 max-h-48 overflow-y-auto">
            {deliveryLogs.length === 0 ? (
              <div className="text-xs text-slate-400 py-3">Chưa có lượt đẩy webhook nào.</div>
            ) : (
              deliveryLogs.map((lg) => (
                <div
                  key={lg.id}
                  className="flex items-center justify-between gap-2 p-2.5 rounded-xl border border-slate-100 dark:border-slate-800 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      {lg.status === 'SENT' ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                      ) : (
                        <XCircle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
                      )}
                      <span className="font-mono font-semibold">{lg.review_id}</span>
                      <Badge tone={lg.status === 'SENT' ? 'success' : 'danger'}>
                        {lg.http_status || lg.status}
                      </Badge>
                    </div>
                    {lg.error_message && (
                      <div className="text-[11px] text-rose-600 truncate mt-0.5">{lg.error_message}</div>
                    )}
                  </div>
                  {lg.status !== 'SENT' && (
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={retryingLogId === lg.id}
                      onClick={() => handleRetryLog(lg.id)}
                    >
                      {retryingLogId === lg.id ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        'Thử lại'
                      )}
                    </Button>
                  )}
                </div>
              ))
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

// CreBy: MenBoyBMN
