import React, { useCallback, useEffect, useState } from 'react';
import { BookmarkPlus, Trash2, Sparkles } from 'lucide-react';
import { api } from '../api/client';
import { Button } from './ui';

export default function ReplyTemplatesBar({
  scenarioTag,
  onInsertTemplate,
  showToast,
}) {
  const [templates, setTemplates] = useState([]);
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');

  const loadTemplates = useCallback(async () => {
    if (!scenarioTag) return;
    try {
      const res = await api.getReplyTemplates(scenarioTag);
      setTemplates(res.templates || []);
    } catch {
      setTemplates([]);
    }
  }, [scenarioTag]);

  useEffect(() => {
    loadTemplates();
  }, [loadTemplates]);

  const handleSave = async (e) => {
    e.preventDefault();
    if (!title.trim() || content.trim().length < 5) return;
    try {
      await api.createReplyTemplate(scenarioTag, {
        title: title.trim(),
        content: content.trim(),
        category: 'custom',
      });
      setTitle('');
      setContent('');
      setAdding(false);
      showToast?.('Đã lưu mẫu câu trả lời nhanh.', 'success');
      loadTemplates();
    } catch (err) {
      showToast?.(err.message || 'Không thể lưu mẫu câu.', 'error');
    }
  };

  return (
    <div className="space-y-2 p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/70 dark:border-slate-700/70">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <span className="text-[11px] font-bold text-slate-600 dark:text-slate-300 flex items-center gap-1">
          <Sparkles className="w-3 h-3 text-indigo-500" />
          <span>Mẫu trả lời nhanh của Shop ({templates.length})</span>
        </span>
        <button
          type="button"
          onClick={() => setAdding((v) => !v)}
          className="text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline inline-flex items-center gap-1"
        >
          <BookmarkPlus className="w-3 h-3" />
          <span>{adding ? 'Đóng' : '+ Lưu mẫu mới'}</span>
        </button>
      </div>

      {adding && (
        <form onSubmit={handleSave} className="space-y-2 pt-1">
          <input
            type="text"
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Tên mẫu ngắn gọn (VD: Đổi size trong 7 ngày)"
            className="w-full h-8 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
          />
          <textarea
            required
            rows={2}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="Nội dung mẫu câu (>= 5 ký tự)..."
            className="w-full p-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
          />
          <div className="flex justify-end">
            <Button type="submit" size="sm" variant="primary">
              Lưu mẫu
            </Button>
          </div>
        </form>
      )}

      {templates.length > 0 && (
        <div className="flex items-center gap-1.5 flex-wrap">
          {templates.map((tpl) => (
            <div
              key={tpl.id}
              className="inline-flex items-center rounded-lg border border-indigo-200 dark:border-indigo-800 bg-white dark:bg-slate-900 text-[11px] overflow-hidden"
            >
              <button
                type="button"
                onClick={() => onInsertTemplate?.(tpl.content)}
                className="px-2 py-1 font-medium text-indigo-700 dark:text-indigo-300 hover:bg-indigo-50 dark:hover:bg-indigo-950/50"
                title={tpl.content}
              >
                {tpl.title}
              </button>
              <button
                type="button"
                onClick={async () => {
                  await api.deleteReplyTemplate(scenarioTag, tpl.id);
                  loadTemplates();
                }}
                className="px-1.5 py-1 text-slate-400 hover:text-rose-600 border-l border-slate-100 dark:border-slate-800"
                title="Xóa mẫu"
              >
                <Trash2 className="w-3 h-3" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
