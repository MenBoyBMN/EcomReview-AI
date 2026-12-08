import React from 'react';
import CskhInboxTab from './CskhInboxTab';
import OwnerReviewsTab from './OwnerReviewsTab';

export default function ReviewsCskhTab({
  scenarioTag,
  shopInfo = null,
  userRole = 'owner',
  currentUser = null,
  initialAspect = '',
  onClearInitialAspect,
  focusReviewId = '',
  onClearFocusReviewId,
  onOpenUploadModal,
  showToast,
  refreshTrigger,
}) {
  const isCskhRole = String(userRole || '').toLowerCase() === 'cskh';
  if (isCskhRole) {
    return (
      <CskhInboxTab
        scenarioTag={scenarioTag}
        shopInfo={shopInfo}
        currentUser={currentUser}
        initialAspect={initialAspect}
        onClearInitialAspect={onClearInitialAspect}
        focusReviewId={focusReviewId}
        onClearFocusReviewId={onClearFocusReviewId}
        showToast={showToast}
        refreshTrigger={refreshTrigger}
      />
    );
  }

  return (
    <OwnerReviewsTab
      scenarioTag={scenarioTag}
      shopInfo={shopInfo}
      initialAspect={initialAspect}
      onClearInitialAspect={onClearInitialAspect}
      focusReviewId={focusReviewId}
      onClearFocusReviewId={onClearFocusReviewId}
      onOpenUploadModal={onOpenUploadModal}
      showToast={showToast}
      refreshTrigger={refreshTrigger}
    />
  );
}

// CreBy: MenBoyBMN
