import React, { useCallback, useEffect, useState } from 'react';
import {
  MessageCircle,
  RefreshCw,
  Send,
  Sparkles,
  Loader2,
  User,
} from 'lucide-react';
import { api } from '../api/client';
import { Card, Button, Badge } from './ui';

const INTENT_BADGE = {
  lead: { label: 'Hỏi mua (Lead)', tone: 'info' },
  complaint: { label: 'Khiếu nại', tone: 'danger' },
  spam: { label: 'Spam', tone: 'neutral' },
  review: { label: 'Đánh giá', tone: 'success' },
};

export default function FacebookMessengerPanel({
  scenarioTag,
  userRole = 'cskh',
  showToast,
}) {
  const [threads, setThreads] = useState([]);
  const [loadingThreads, setLoadingThreads] = useState(true);
  const [intentFilter, setIntentFilter] = useState('');
  const [activeThreadId, setActiveThreadId] = useState('');
  const [messages, setMessages] = useState([]);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [replyText, setReplyText] = useState('');
  const [drafting, setDrafting] = useState(false);
  const [sending, setSending] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const loadThreads = useCallback(async () => {
    if (!scenarioTag) return;
    try {
      setLoadingThreads(true);
      const res = await api.getFacebookMessengerThreads(scenarioTag, {
        intentTag: intentFilter,
        limit: 50,
      });
      const list = res.threads || [];
      setThreads(list);
      if (list.length > 0 && !list.some((t) => t.thread_id === activeThreadId)) {
        setActiveThreadId(list[0].thread_id);
      }
    } catch (err) {
      showToast?.(err.message || 'Không thể tải danh sách Messenger.', 'error');
    } finally {
      setLoadingThreads(false);
    }
  }, [scenarioTag, intentFilter, activeThreadId, showToast]);

  useEffect(() => {
    loadThreads();
  }, [loadThreads]);

  const loadMessages = useCallback(async (tid) => {
    if (!scenarioTag || !tid) {
      setMessages([]);
      return;
    }
    try {
      setLoadingMsgs(true);
      const res = await api.getFacebookMessengerMessages(scenarioTag, tid);
      setMessages(res.messages || []);
    } catch {
      setMessages([]);
    } finally {
      setLoadingMsgs(false);
    }
  }, [scenarioTag]);

  useEffect(() => {
    loadMessages(activeThreadId);
  }, [activeThreadId, loadMessages]);

  const handleSync = async () => {
    try {
      setSyncing(true);
      const res = await api.syncFacebookMessenger(scenarioTag);
      showToast?.(
        `Đã đồng bộ ${res.synced_threads || 0} hội thoại Messenger (${res.synced_messages || 0} tin nhắn).`,
        'success'
      );
      loadThreads();
      if (activeThreadId) loadMessages(activeThreadId);
    } catch (err) {
      showToast?.(err.message || 'Chưa kết nối Facebook Page Access Token hợp lệ.', 'error');
    } finally {
      setSyncing(false);
    }
  };

  const handleDraft = async () => {
    if (!activeThreadId) return;
    try {
      setDrafting(true);
      const res = await api.draftFacebookMessengerReply(scenarioTag, activeThreadId);
      setReplyText(res.reply_text || '');
      showToast?.('AI đã gợi ý câu trả lời Messenger.', 'success');
    } catch (err) {
      showToast?.(err.message || 'Không thể tạo gợi ý AI.', 'error');
    } finally {
      setDrafting(false);
    }
  };

  const handleSend = async (e) => {
    e.preventDefault();
    if (!activeThreadId || !replyText.trim()) return;
    try {
      setSending(true);
      await api.replyFacebookMessengerThread(scenarioTag, activeThreadId, replyText.trim());
      setReplyText('');
      showToast?.('Đã gửi tin nhắn Messenger.', 'success');
      loadMessages(activeThreadId);
      loadThreads();
    } catch (err) {
      showToast?.(err.message || 'Không thể gửi tin nhắn.', 'error');
    } finally {
      setSending(false);
    }
  };

  const activeThread = threads.find((t) => t.thread_id === activeThreadId) || null;

  return (
    <Card padding="p-0" className="overflow-hidden">
      <div className="grid grid-cols-1 lg:grid-cols-12 min-h-[460px]">
        {/* Left Thread List */}
        <div className="lg:col-span-4 border-b lg:border-b-0 lg:border-r border-slate-200 dark:border-slate-800 flex flex-col">
          <div className="p-3 border-b border-slate-200 dark:border-slate-800 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
                <MessageCircle className="w-4 h-4 text-blue-600" />
                <span>Hộp thư Messenger ({threads.length})</span>
              </div>
              <div className="flex items-center gap-1">
                {userRole !== 'cskh' && (
                  <Button size="sm" variant="secondary" onClick={handleSync} disabled={syncing}>
                    {syncing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                    <span>Đồng bộ</span>
                  </Button>
                )}
              </div>
            </div>
            <div className="flex items-center gap-1 flex-wrap">
              {[
                { id: '', label: 'Tất cả' },
                { id: 'lead', label: 'Hỏi mua' },
                { id: 'complaint', label: 'Khiếu nại' },
              ].map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setIntentFilter(f.id)}
                  className={`px-2 py-1 rounded-lg text-[11px] font-semibold border ${
                    intentFilter === f.id
                      ? 'bg-blue-600 text-white border-blue-600'
                      : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700'
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800/70 max-h-[420px]">
            {loadingThreads ? (
              <div className="p-6 text-center text-xs text-slate-400">Đang tải hội thoại...</div>
            ) : threads.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                Chưa có tin nhắn Messenger nào từ Fanpage hoặc Webhook.
              </div>
            ) : (
              threads.map((t) => {
                const ib = INTENT_BADGE[t.intent_tag] || INTENT_BADGE.lead;
                const active = t.thread_id === activeThreadId;
                return (
                  <button
                    key={t.thread_id}
                    type="button"
                    onClick={() => setActiveThreadId(t.thread_id)}
                    className={`w-full text-left p-3 hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors ${
                      active ? 'bg-blue-50/70 dark:bg-blue-950/30 border-l-2 border-l-blue-600' : ''
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold text-slate-900 dark:text-white truncate">
                        {t.customer_name || t.psid}
                      </span>
                      <div className="flex items-center gap-1 shrink-0">
                        {Number(t.unread_count || 0) > 0 && (
                          <span className="px-1.5 py-0.5 rounded-full bg-rose-600 text-white text-[10px] font-bold">
                            {t.unread_count}
                          </span>
                        )}
                        <Badge tone={ib.tone}>{ib.label}</Badge>
                      </div>
                    </div>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate mt-1">
                      {t.last_message_text || '—'}
                    </p>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Right Conversation View */}
        <div className="lg:col-span-8 flex flex-col">
          {!activeThread ? (
            <div className="flex-1 flex items-center justify-center p-8 text-xs text-slate-400">
              Chọn một hội thoại bên trái để xem lịch sử và trả lời khách hàng.
            </div>
          ) : (
            <>
              <div className="p-3.5 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="w-8 h-8 rounded-full bg-blue-100 dark:bg-blue-950 text-blue-700 dark:text-blue-300 flex items-center justify-center">
                    <User className="w-4 h-4" />
                  </div>
                  <div>
                    <div className="text-xs font-bold text-slate-900 dark:text-white">
                      {activeThread.customer_name || activeThread.psid}
                    </div>
                    <div className="text-[11px] font-mono text-slate-400">PSID: {activeThread.psid}</div>
                  </div>
                </div>
                <Badge tone={(INTENT_BADGE[activeThread.intent_tag] || INTENT_BADGE.lead).tone}>
                  {(INTENT_BADGE[activeThread.intent_tag] || INTENT_BADGE.lead).label}
                </Badge>
              </div>

              <div className="flex-1 p-4 space-y-2.5 overflow-y-auto max-h-[300px] bg-slate-50/50 dark:bg-slate-950/30">
                {loadingMsgs ? (
                  <div className="text-center text-xs text-slate-400 py-8">Đang tải tin nhắn...</div>
                ) : messages.length === 0 ? (
                  <div className="text-center text-xs text-slate-400 py-8">Chưa có lịch sử chi tiết.</div>
                ) : (
                  messages.map((m) => {
                    const isPage = m.sender_type === 'page';
                    return (
                      <div key={m.id || m.mid} className={`flex ${isPage ? 'justify-end' : 'justify-start'}`}>
                        <div
                          className={`max-w-[80%] px-3.5 py-2 rounded-2xl text-xs leading-relaxed ${
                            isPage
                              ? 'bg-blue-600 text-white rounded-br-sm'
                              : 'bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 border border-slate-200 dark:border-slate-700 rounded-bl-sm'
                          }`}
                        >
                          <div>{m.message_text}</div>
                          <div className={`text-[10px] mt-1 ${isPage ? 'text-blue-100' : 'text-slate-400'}`}>
                            {m.sent_by || (isPage ? 'Page' : 'Khách')}
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>

              <form
                onSubmit={handleSend}
                className="p-3 border-t border-slate-200 dark:border-slate-800 space-y-2 bg-white dark:bg-slate-900"
              >
                <textarea
                  rows={2}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  placeholder="Nhập tin nhắn trả lời khách qua Messenger..."
                  className="w-full p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-xs"
                />
                <div className="flex items-center justify-between gap-2">
                  <Button type="button" size="sm" variant="secondary" onClick={handleDraft} disabled={drafting}>
                    {drafting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                    <span>AI gợi ý trả lời</span>
                  </Button>
                  <Button type="submit" size="sm" variant="primary" disabled={sending || !replyText.trim()}>
                    {sending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                    <span>Gửi Messenger</span>
                  </Button>
                </div>
              </form>
            </>
          )}
        </div>
      </div>
    </Card>
  );
}

// CreBy: MenBoyBMN
