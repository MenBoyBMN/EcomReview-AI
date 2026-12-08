import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import { BackendErrorState } from './ui';
import AdminOverviewSection from './admin/AdminOverviewSection';
import AdminUsersSection from './admin/AdminUsersSection';
import AdminTenantsSection from './admin/AdminTenantsSection';
import AdminJobsSection from './admin/AdminJobsSection';
import AdminAiPlatformSection from './admin/AdminAiPlatformSection';
import AdminAuditSection from './admin/AdminAuditSection';

export default function AdminConsoleTab({
  activeSection = 'admin-overview',
  onNavigateSection,
  onFailedJobsCountChange,
  currentUser = null,
  pilotShops = [],
  onShopsChanged,
  onOpenCapacityModal,
  refreshTrigger = 0,
  showToast,
}) {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [industries, setIndustries] = useState([]);
  const [dlqEntries, setDlqEntries] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);

  // Audit log query filters
  const [auditShopFilter, setAuditShopFilter] = useState('');
  const [auditRoleFilter, setAuditRoleFilter] = useState('');
  const [auditSearchQuery, setAuditSearchQuery] = useState('');

  const loadAdminData = useCallback(async () => {
    try {
      setLoading(true);
      setLoadError(null);
      const [ovRes, uRes, indRes, dlqRes, jobsRes, auditRes] = await Promise.all([
        api.getAdminOverview(''),
        api.getAdminUsers(),
        api.getIndustries().catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { industries: [] };
        }),
        api.getAdminDlq(50).catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { entries: [] };
        }),
        api.getAdminJobs({ limit: 80 }).catch((err) => {
          if (err.isBackendUnreachable) throw err;
          return { jobs: [] };
        }),
        api
          .getAuditLogs(auditShopFilter, 150, {
            actorRole: auditRoleFilter,
            search: auditSearchQuery,
          })
          .catch((err) => {
            if (err.isBackendUnreachable) throw err;
            return { logs: [] };
          }),
      ]);

      setOverview(ovRes);
      setUsers(uRes?.users || []);
      setIndustries(indRes?.industries || []);
      const dlqList = dlqRes?.entries || [];
      setDlqEntries(dlqList);
      setJobs(jobsRes?.jobs || []);
      setAuditLogs(auditRes?.logs || []);
      onFailedJobsCountChange?.(dlqList.length);
    } catch (err) {
      const msg = err.message || 'Không thể tải dữ liệu quản trị từ máy chủ Backend';
      setLoadError(msg);
      showToast?.(msg, 'error');
    } finally {
      setLoading(false);
    }
  }, [
    auditShopFilter,
    auditRoleFilter,
    auditSearchQuery,
    onFailedJobsCountChange,
    showToast,
  ]);

  useEffect(() => {
    loadAdminData();
  }, [loadAdminData, refreshTrigger]);

  const tenants = overview?.tenants?.length ? overview.tenants : pilotShops;

  if (!loading && loadError && !overview) {
    return <BackendErrorState message={loadError} onRetry={loadAdminData} />;
  }

  if (activeSection === 'admin-users') {
    return (
      <AdminUsersSection
        users={users}
        tenants={tenants}
        currentUser={currentUser}
        loading={loading}
        onDataChanged={loadAdminData}
        showToast={showToast}
      />
    );
  }

  if (activeSection === 'admin-tenants') {
    return (
      <AdminTenantsSection
        tenants={tenants}
        industries={industries}
        loading={loading}
        onDataChanged={loadAdminData}
        onShopsChanged={onShopsChanged}
        showToast={showToast}
      />
    );
  }

  if (activeSection === 'admin-jobs') {
    return (
      <AdminJobsSection
        dlqEntries={dlqEntries}
        jobs={jobs}
        tenants={tenants}
        loading={loading}
        onDataChanged={loadAdminData}
        showToast={showToast}
      />
    );
  }

  if (activeSection === 'admin-ai') {
    return <AdminAiPlatformSection overview={overview} industries={industries} loading={loading} />;
  }

  if (activeSection === 'admin-audit') {
    return (
      <AdminAuditSection
        auditLogs={auditLogs}
        tenants={tenants}
        shopFilter={auditShopFilter}
        roleFilter={auditRoleFilter}
        searchQuery={auditSearchQuery}
        onShopFilterChange={setAuditShopFilter}
        onRoleFilterChange={setAuditRoleFilter}
        onSearchQueryChange={setAuditSearchQuery}
        onRefresh={loadAdminData}
        loading={loading}
      />
    );
  }

  return (
    <AdminOverviewSection
      overview={overview}
      loading={loading}
      onRefresh={loadAdminData}
      onNavigateSection={onNavigateSection}
      onOpenCapacityModal={onOpenCapacityModal}
    />
  );
}

// CreBy: MenBoyBMN
