import React, { useEffect, useState, useRef, useCallback } from 'react';
import { Bell, CheckCheck, AlertTriangle, MessageSquareText, UserCheck } from 'lucide-react';
import { api } from '../api/client';

export default function NotificationBell({
  currentUser,
  onSelectNotification,
  refreshTrigger = 0,
}) {
  const [open, setOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifications, setNotifications] = useState([]);
  const [loading, setLoading] = useState(false);
  const containerRef = useRef(null);

  const isAuthUser = Boolean(currentUser?.auth_type === 'jwt' && currentUser?.role !== 'admin');

  const fetchNotifications = useCallback(async () => {
    if (!isAuthUser) return;
    try {
      const res = await api.getNotifications({ limit: 25 });
      setUnreadCount(Number(res?.unread_count || 0));
      setNotifications(res?.notifications || []);
    } catch {
      // Ignore transient polling failures
    }
  }, [isAuthUser]);

  useEffect(() => {
    if (!isAuthUser) return undefined;
    fetchNotifications();
    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      fetchNotifications();
    }, 25000);
    return () => clearInterval(timer);
  }, [isAuthUser, fetchNotifications, refreshTrigger]);

  useEffect(() => {
    const onOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onOutside);
    return () => document.removeEventListener('mousedown', onOutside);
  }, []);

  if (!isAuthUser) return null;

  const handleToggle = async () => {
    const next = !open;
    setOpen(next);
    if (next) {
      setLoading(true);
      await fetchNotifications();
      setLoading(false);
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await api.markNotificationsRead(null);
      setUnreadCount(0);
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
    } catch {
      // Ignore
    }
  };

  const handleClickItem = async (item) => {
    setOpen(false);
    if (!item.is_read) {
      try {
        await api.markNotificationsRead(item.id);
        setUnreadCount((c) => Math.max(0, c - 1));
        setNotifications((prev) =>
          prev.map((n) => (n.id === item.id ? { ...n, is_read: true } : n))
        );
      } catch {
        // Ignore
      }
    }
    onSelectNotification?.(item);
  };

  const getEventIcon = (eventType) => {
    if (eventType === 'REPLY_RETURNED') {
      return <AlertTriangle className="w-4 h-4 text-rose-500 shrink-0" />;
    }
    if (eventType === 'APPROVAL_REQUESTED') {
      return <MessageSquareText className="w-4 h-4 text-amber-500 shrink-0" />;
    }
    return <UserCheck className="w-4 h-4 text-indigo-500 shrink-0" />;
  };

  return (
    <div className="relative" ref={containerRef}>
      <button
        type="button"
        onClick={handleToggle}
        aria-label="Thông báo công việc"
        title="Thông báo giao việc & phê duyệt"
        className="relative h-9 w-9 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700 flex items-center justify-center transition"
      >
        <Bell className="w-4 h-4" />
        {unreadCount > 0 && (
          <span className="absolute -top-1 -right-1 min-w-[18px] h-[18px] px-1 rounded-full bg-rose-600 text-white text-[10px] font-bold tabular-nums flex items-center justify-center shadow">
            {unreadCount > 99 ? '99+' : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 mt-2 w-80 sm:w-96 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-2xl z-50 overflow-hidden animate-fade-in">
          <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between gap-2">
            <div>
              <div className="text-xs font-bold text-slate-900 dark:text-white">
                Thông báo xử lý đánh giá
              </div>
              <div className="text-[11px] text-slate-500">
                {unreadCount > 0 ? `${unreadCount} thông báo chưa đọc` : 'Đã đọc tất cả'}
              </div>
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={handleMarkAllRead}
                className="inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline"
              >
                <CheckCheck className="w-3.5 h-3.5" />
                <span>Đọc hết</span>
              </button>
            )}
          </div>

          <div className="max-h-96 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800/80">
            {loading && notifications.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                Đang tải thông báo...
              </div>
            ) : notifications.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                Chưa có thông báo giao việc hoặc phê duyệt nào.
              </div>
            ) : (
              notifications.map((n) => (
                <button
                  key={n.id}
                  type="button"
                  onClick={() => handleClickItem(n)}
                  className={`w-full text-left px-4 py-3 flex items-start gap-2.5 transition hover:bg-slate-50 dark:hover:bg-slate-800/60 ${
                    !n.is_read ? 'bg-indigo-50/40 dark:bg-indigo-950/20' : ''
                  }`}
                >
                  <div className="mt-0.5">{getEventIcon(n.event_type)}</div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900 dark:text-slate-100 truncate">
                        {n.title}
                      </span>
                      {!n.is_read && (
                        <span className="w-2 h-2 rounded-full bg-indigo-600 shrink-0" />
                      )}
                    </div>
                    {n.body && (
                      <p className="text-[11px] text-slate-600 dark:text-slate-400 mt-0.5 line-clamp-2">
                        {n.body}
                      </p>
                    )}
                    <div className="text-[10px] text-slate-400 mt-1 flex items-center gap-2">
                      <span>{n.scenario_tag}</span>
                      {n.created_at && (
                        <span>• {String(n.created_at).slice(0, 16).replace('T', ' ')}</span>
                      )}
                    </div>
                  </div>
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
