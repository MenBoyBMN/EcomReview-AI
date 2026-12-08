import React from 'react';
import { Globe, Store } from 'lucide-react';

const SIZE_CLASSES = {
  xs: { box: 'w-4 h-4 rounded-sm', icon: 'w-2.5 h-2.5' },
  sm: { box: 'w-5 h-5 rounded-md', icon: 'w-3 h-3' },
  md: { box: 'w-9 h-9 rounded-xl', icon: 'w-4 h-4' },
  lg: { box: 'w-10 h-10 rounded-xl', icon: 'w-5 h-5' },
};

const LOGO_ASSETS = {
  shopee: { src: '/logos/shopee.png', alt: 'Shopee', fit: 'object-cover' },
  tiktok: { src: '/logos/tiktok.png', alt: 'TikTok Shop', fit: 'object-contain' },
  facebook: { src: '/logos/facebook.png', alt: 'Facebook Fanpage', fit: 'object-contain' },
};

export default function ShopTypeIcon({ shopType = 'shopee', size = 'md', className = '' }) {
  const norm = String(shopType || 'shopee').toLowerCase();
  const sz = SIZE_CLASSES[size] || SIZE_CLASSES.md;
  const asset = LOGO_ASSETS[norm];

  if (asset) {
    return (
      <span
        className={`inline-flex items-center justify-center shrink-0 overflow-hidden select-none ${sz.box} ${className}`}
      >
        <img
          src={asset.src}
          alt={asset.alt}
          className={`w-full h-full ${asset.fit}`}
          draggable={false}
        />
      </span>
    );
  }

  const isWebsite = norm === 'website';
  const Icon = isWebsite ? Globe : Store;
  const gradient = isWebsite
    ? 'from-violet-600 to-purple-500'
    : 'from-emerald-600 to-teal-500';

  return (
    <span
      className={`inline-flex items-center justify-center shrink-0 bg-gradient-to-br ${gradient} text-white select-none ${sz.box} ${className}`}
    >
      <Icon className={sz.icon} />
    </span>
  );
}

// CreBy: MenBoyBMN
