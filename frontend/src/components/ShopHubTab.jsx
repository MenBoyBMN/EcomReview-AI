import React, { useMemo, useState } from 'react';
import {
  PlusCircle,
  ArrowRight,
  Store,
  Lock,
  MessageSquare,
  Star,
  AlertCircle,
} from 'lucide-react';
import { ALL_SHOP_TYPES, getShopTypeMeta } from '../constants/taxonomy';
import { Card, Button, Badge, EmptyState, SectionHeader } from './ui';
import ShopTypeIcon from './ShopTypeIcon';

export default function ShopHubTab({
  pilotShops = [],
  onSelectShop,
  onOpenCreateWizard,
  onOpenTeamModal,
}) {
  const [filterType, setFilterType] = useState('all');

  const countsByType = useMemo(() => {
    const counts = { all: pilotShops.length };
    ALL_SHOP_TYPES.forEach((t) => {
      counts[t.code] = 0;
    });
    pilotShops.forEach((s) => {
      const st = String(s.shop_type || s.platforms?.[0] || 'shopee').toLowerCase();
      counts[st] = (counts[st] || 0) + 1;
    });
    return counts;
  }, [pilotShops]);

  const filteredShops = useMemo(() => {
    if (filterType === 'all') return pilotShops;
    return pilotShops.filter(
      (s) => String(s.shop_type || s.platforms?.[0] || 'shopee').toLowerCase() === filterType
    );
  }, [pilotShops, filterType]);

  return (
    <div className="space-y-5">
      <SectionHeader
        icon={Store}
        title="Trung tâm Gian hàng của bạn"
        subtitle="Mỗi gian hàng gắn với đúng 1 kênh (Shopee, TikTok, Facebook, Website riêng hoặc Cửa hàng Offline) — dữ liệu, AI & đội ngũ CSKH vận hành độc lập."
        actions={
          <div className="flex items-center gap-2">
            {onOpenTeamModal && (
              <Button variant="secondary" onClick={onOpenTeamModal}>
                Quản lý nhân viên CSKH
              </Button>
            )}
            <Button variant="primary" onClick={onOpenCreateWizard}>
              <PlusCircle className="w-4 h-4" />
              <span>Tạo gian hàng mới</span>
            </Button>
          </div>
        }
      />

      {/* Filter Pills by 5 shop_types */}
      <div className="flex items-center gap-2 flex-wrap">
        <button
          type="button"
          onClick={() => setFilterType('all')}
          className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition-colors ${
            filterType === 'all'
              ? 'bg-slate-900 text-white border-slate-900 dark:bg-white dark:text-slate-900'
              : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50'
          }`}
        >
          Tất cả ({countsByType.all})
        </button>
        {ALL_SHOP_TYPES.map((t) => {
          const active = filterType === t.code;
          return (
            <button
              key={t.code}
              type="button"
              onClick={() => setFilterType(t.code)}
              className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition-colors inline-flex items-center gap-1.5 ${
                active
                  ? 'bg-indigo-600 text-white border-indigo-600'
                  : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50'
              }`}
            >
              <span>
                <ShopTypeIcon shopType={t.code} size="xs" />
              </span>
              <span>{t.label}</span>
              <span className="opacity-75">({countsByType[t.code] || 0})</span>
            </button>
          );
        })}
      </div>

      {filteredShops.length === 0 ? (
        <Card>
          <EmptyState
            icon={Store}
            title={
              filterType === 'all'
                ? 'Bạn chưa có gian hàng nào'
                : `Chưa có gian hàng loại ${getShopTypeMeta(filterType).label}`
            }
            description="Nhấn 'Tạo gian hàng mới' để mở trình hướng dẫn 3 bước: chọn đúng loại kênh kinh doanh để hệ thống thiết lập giao diện, bộ phân tích AI và quy trình CSKH tối ưu nhất."
            action={
              <Button variant="primary" onClick={onOpenCreateWizard}>
                <PlusCircle className="w-4 h-4" />
                <span>Tạo gian hàng đầu tiên</span>
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredShops.map((shop) => {
            const st = String(shop.shop_type || shop.platforms?.[0] || 'shopee').toLowerCase();
            const meta = getShopTypeMeta(st);
            const summary = shop.hub_summary || {};
            const totalReviews = Number(summary.total_reviews || 0);
            const avgRating = summary.avg_rating;
            const unrepliedCount = Number(summary.unreplied_count || 0);
            const locked = shop.is_active === false;

            return (
              <Card
                key={shop.slug}
                className="flex flex-col justify-between gap-4 hover:border-indigo-300 dark:hover:border-indigo-700 transition-colors"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <ShopTypeIcon shopType={st} size="lg" />
                      <div className="min-w-0">
                        <div className="text-sm font-bold text-slate-900 dark:text-white truncate">
                          {shop.name}
                        </div>
                        <div className="text-[11px] font-mono text-slate-400 truncate">
                          {shop.slug}
                        </div>
                      </div>
                    </div>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border shrink-0 ${meta.badgeClass}`}
                    >
                      {meta.shortLabel}
                    </span>
                  </div>

                  {locked && (
                    <div className="p-2 rounded-lg bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-[11px] text-rose-700 dark:text-rose-300 flex items-center gap-1.5">
                      <Lock className="w-3.5 h-3.5 shrink-0" />
                      <span>Đang tạm khóa{shop.locked_reason ? `: ${shop.locked_reason}` : ''}</span>
                    </div>
                  )}

                  {/* Per-shop isolated quick metrics */}
                  <div className="grid grid-cols-3 gap-2 pt-1">
                    <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
                      <div className="text-[10px] text-slate-500 flex items-center gap-1">
                        <MessageSquare className="w-3 h-3" />
                        <span>Phản hồi</span>
                      </div>
                      <div className="text-sm font-bold text-slate-900 dark:text-white mt-0.5 tabular-nums">
                        {totalReviews}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
                      <div className="text-[10px] text-slate-500 flex items-center gap-1">
                        <Star className="w-3 h-3" />
                        <span>Điểm TB</span>
                      </div>
                      <div className="text-sm font-bold text-slate-900 dark:text-white mt-0.5 tabular-nums">
                        {avgRating !== null && avgRating !== undefined ? `${avgRating}★` : '—'}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800">
                      <div className="text-[10px] text-slate-500 flex items-center gap-1">
                        <AlertCircle className="w-3 h-3" />
                        <span>Chưa trả lời</span>
                      </div>
                      <div
                        className={`text-sm font-bold mt-0.5 tabular-nums ${
                          unrepliedCount > 0 ? 'text-amber-600 dark:text-amber-400' : 'text-slate-900 dark:text-white'
                        }`}
                      >
                        {unrepliedCount}
                      </div>
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                  <Badge tone="neutral">{shop.industry || 'raincoat'}</Badge>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => onSelectShop?.(shop.slug)}
                  >
                    <span>Vào quản lý</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}

// CreBy: MenBoyBMN
