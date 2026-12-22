import React, { useState, useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { T, MONO, SANS } from '../../theme/tokens';
import { AIDecisionLogTab } from '../ai/AIDecisionLogTab';
import { ExceptionsTab } from '../exceptions/ExceptionsTab';
import { CrossChecksTab } from '../fundTabs/CrossChecksTab';
import { JournalEntriesTab } from '../fundTabs/JournalEntriesTab';
import { FinancialStatementsTab } from '../fundTabs/FinancialStatementsTab';
import { FootnoteEditorTab } from '../fundTabs/FootnoteEditorTab';
import { DataExplorerTab } from '../fundTabs/DataExplorerTab';
import { LpaVerificationTab } from '../fundTabs/LpaVerificationTab';
import { WorkpapersTab } from '../fundTabs/WorkpapersTab';
import { Slice2PendingState } from '../fundTabs/Slice2PendingState';
import {
  RealDataExplorerView,
  RealWorkpapersView,
  RealCrossChecksView,
  RealStpSettingsDrawer,
} from '../fundTabs/RealStpTabs';
import { SidewinderWorkspace } from './SidewinderWorkspace';
import { ApprovalWaterfallBar } from '../layout/ApprovalWaterfallBar';
import { FundSelectorCombobox } from '../layout/FundSelectorCombobox';
import { SlaPill } from '../primitives/Pills';
import { PdfModal } from '../modals/PdfModal';
import { WORKPAPER_TEMPLATES } from '../../data/workpapers';
import { apiClient, getStoredAccessToken } from '../../lib/api';
import { stpApi, type StpPipelineResponse } from '../../lib/stpApi';
import type { ApiFundWorkspaceResponse } from '../../lib/fundMapper';

const PROTOTYPE_PERIODS = [
  "December 31, 2024",
  "September 30, 2024",
  "June 30, 2024",
  "March 31, 2024",
  "December 31, 2023",
  "September 30, 2023",
];

const SLICE2_TABS = new Set([
  "exceptions",
  "ai_log",
  "journals",
  "lpa_terms",
]);

export function FundView({
  fund,
  fundSeeds,
  exceptions,
  approval,
  currentUser,
  masterFeeds,
  blockedFunds,
  onUpdateFeedRecord,
  onSelectFund,
  onResolve,
  onReopen,
  onUpdate,
  onAddThread,
  onSubmit,
  onApprove,
  onBack,
  demoActiveExcId,
  demoTypingText,
  demoShouldSubmit,
  fxOverrideActive,
  returnToGlobal,
  initialTab = null,
  initialDocumentId = null,
  onOpenOnboarding,
  onRequireRelogin,
}: any) {
  const queryClient = useQueryClient();
  const isReal = Boolean(fund?.isRealBackend && fund?.dbId);
  const [tab, setTab] = useState<string>(initialTab || (isReal ? "statements" : "exceptions"));
  const [publishDocId, setPublishDocId] = useState<string | null>(
    initialDocumentId || fund?.primaryDocumentId || null
  );
  const [showFundPdf, setShowFundPdf] = useState(false);
  const [showStpSettings, setShowStpSettings] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [sharedTemplates, setSharedTemplates] = useState(WORKPAPER_TEMPLATES);

  const {
    data: realWorkspace,
    isLoading: workspaceLoading,
    isError: workspaceError,
    error: workspaceErrObj,
    refetch: refetchWorkspace,
  } = useQuery<ApiFundWorkspaceResponse>({
    queryKey: ["fund-workspace", fund?.dbId],
    enabled: isReal,
    queryFn: async () => {
      const { data, error, response } = await apiClient.GET("/api/v1/funds/{fund_id}/workspace", {
        params: { path: { fund_id: fund.dbId } },
      });
      if (error || !data) {
        const msg =
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : response?.status === 401
              ? "Your session expired. Please sign in again."
              : `Unable to load fund workspace (HTTP ${response?.status ?? "network error"}).`;
        throw new Error(msg);
      }
      return data as ApiFundWorkspaceResponse;
    },
  });

  const {
    data: stpPipeline,
    isLoading: stpLoading,
  } = useQuery<StpPipelineResponse>({
    queryKey: ["stp-pipeline", fund?.dbId],
    enabled: isReal,
    queryFn: () => stpApi.getFundPipeline(fund.dbId),
  });

  const handleStpMutated = () => {
    queryClient.invalidateQueries({ queryKey: ["fund-workspace", fund?.dbId] });
    queryClient.invalidateQueries({ queryKey: ["stp-pipeline", fund?.dbId] });
    queryClient.invalidateQueries({ queryKey: ["sidewinder-documents"] });
    queryClient.invalidateQueries({ queryKey: ["sidewinder-workspace"] });
    queryClient.invalidateQueries({ queryKey: ["sidewinder-pages"] });
    queryClient.invalidateQueries({ queryKey: ["funds"] });
  };

  const availablePeriods = isReal
    ? (realWorkspace?.periods?.length
        ? realWorkspace.periods.map((p) => p.period_label)
        : fund?.periods?.length
          ? fund.periods
          : [fund?.period || "Current Period"])
    : PROTOTYPE_PERIODS;

  const [activePeriod, setActivePeriod] = useState(availablePeriods[0] || fund?.period || "December 31, 2024");

  useEffect(() => {
    if (availablePeriods.length > 0 && !availablePeriods.includes(activePeriod)) {
      setActivePeriod(availablePeriods[0]);
    }
  }, [availablePeriods, activePeriod]);

  useEffect(() => {
    if (initialTab) setTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    if (initialDocumentId) setPublishDocId(initialDocumentId);
  }, [initialDocumentId]);

  const handleDownloadRealPdf = async () => {
    const docId =
      publishDocId ||
      realWorkspace?.primary_document?.id ||
      fund?.primaryDocumentId;
    if (!docId) {
      setTab("publishing");
      return;
    }
    setDownloadingPdf(true);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/sidewinder/documents/${docId}/pdf`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) return;
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${fund.fund_id}_report.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setDownloadingPdf(false);
    }
  };

  const handleNextFund = () => {
    const currentIndex = blockedFunds.findIndex((f: any) => f.fund_id === fund.fund_id);
    if (currentIndex !== -1 && currentIndex < blockedFunds.length - 1) {
      onSelectFund(blockedFunds[currentIndex + 1]);
    } else if (blockedFunds.length > 0 && blockedFunds[0].fund_id !== fund.fund_id) {
      onSelectFund(blockedFunds[0]);
    } else {
      onBack();
    }
  };

  const docCount = isReal
    ? realWorkspace?.documents?.length ?? fund?.documentCount ?? 0
    : 0;
  const stmtCount = isReal
    ? realWorkspace?.primary_document?.statements?.length ?? fund?.statementCount ?? 0
    : null;
  const noteCount = isReal
    ? realWorkspace?.primary_document?.notes?.length ?? fund?.noteCount ?? 0
    : null;

  const tbCount = isReal ? stpPipeline?.trial_balance?.length ?? null : null;
  const wpCount = isReal ? stpPipeline?.workpapers?.length ?? null : null;
  const ccPassed = isReal
    ? stpPipeline?.cross_checks?.filter((c) => c.status === "PASS").length ?? null
    : null;
  const ccTotal = isReal ? stpPipeline?.cross_checks?.length ?? null : null;

  const TABS = isReal
    ? [
        {
          key: "explorer",
          label: tbCount ? `Data Explorer (${tbCount} GL)` : "Data Explorer",
          slice2: false,
        },
        {
          key: "workpapers",
          label: wpCount ? `Workpapers (${wpCount})` : "Workpapers",
          slice2: false,
        },
        {
          key: "cross_checks",
          label:
            ccTotal && ccTotal > 0 ? `Cross Checks (${ccPassed}/${ccTotal})` : "Cross Checks",
          slice2: false,
          dividerAfter: true,
        },
        {
          key: "statements",
          label: stmtCount !== null ? `Financial Statements (${stmtCount})` : "Financial Statements",
          slice2: false,
        },
        {
          key: "footnotes",
          label: noteCount !== null ? `Footnote Editor (${noteCount})` : "Footnote Editor",
          slice2: false,
        },
        {
          key: "publishing",
          label: docCount > 0 ? `Publishing (Sidewinder · ${docCount})` : "Publishing (Sidewinder)",
          slice2: false,
          accent: true,
          dividerAfter: true,
        },
        { key: "exceptions", label: "Exceptions", slice2: true },
        { key: "ai_log", label: "AI Decision Log", slice2: true },
        { key: "journals", label: "Journal Entries", slice2: true },
        { key: "lpa_terms", label: "Key Economic Terms", slice2: true },
      ]
    : [
        { key: "statements", label: "Financial Statements", slice2: false },
        { key: "footnotes", label: "Footnote Editor", slice2: false },
        { key: "publishing", label: "Publishing (Sidewinder)", slice2: false, accent: true, dividerAfter: true },
        { key: "exceptions", label: `Exceptions (${exceptions.length})`, slice2: false },
        { key: "ai_log", label: "AI Decision Log", slice2: false },
        { key: "explorer", label: "Data Explorer", slice2: false },
        { key: "journals", label: "Journal Entries", slice2: false },
        { key: "workpapers", label: "Workpapers", slice2: false },
        { key: "cross_checks", label: "Cross Checks", slice2: false },
        { key: "lpa_terms", label: "Key Economic Terms", slice2: false },
      ];

  useEffect(() => {
    const handle = () => setTab("journals");
    window.addEventListener("open-journal", handle);
    return () => window.removeEventListener("open-journal", handle);
  }, []);

  const primaryDoc = realWorkspace?.primary_document ?? null;

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "calc(100vh - 52px)", minHeight: 0 }}>
      <div
        style={{
          background: T.navyHeader,
          padding: "8px 20px",
          flexShrink: 0,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 10,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0, flexWrap: "wrap" }}>
          <button
            onClick={onBack}
            title="Back to Fund Dashboard"
            style={{
              ...SANS,
              fontSize: 11.5,
              fontWeight: 700,
              padding: "4px 10px",
              borderRadius: 5,
              background: "rgba(255,255,255,0.14)",
              color: "#ffffff",
              border: "1px solid rgba(255,255,255,0.26)",
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
          >
            ← Funds
          </button>
          <FundSelectorCombobox fund={fund} fundSeeds={fundSeeds} onSelectFund={onSelectFund} />
          <div style={{ display: "flex", alignItems: "center", gap: 6, color: "#94a3b8", fontSize: 12, ...SANS, whiteSpace: "nowrap" }}>
            <span>| {fund.series} ·</span>
            <select
              value={activePeriod}
              onChange={(e) => setActivePeriod(e.target.value)}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 500,
                color: "#cbd5e1",
                background: "transparent",
                border: "none",
                outline: "none",
                cursor: "pointer",
                padding: "0 2px",
              }}
            >
              {availablePeriods.map((p: string) => (
                <option key={p} value={p} style={{ color: T.textPrimary, background: T.cardBg }}>
                  {p}
                </option>
              ))}
            </select>
          </div>

          {isReal ? (
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0, flexWrap: "wrap" }}>
              <span
                style={{
                  ...MONO,
                  fontSize: 10,
                  fontWeight: 700,
                  padding: "3px 8px",
                  borderRadius: 4,
                  background: "rgba(245, 158, 11, 0.16)",
                  color: "#fcd34d",
                  border: "1px solid rgba(245, 158, 11, 0.35)",
                }}
              >
                {fund.lifecycleStatus || "CONFIGURING"}
              </span>
              {(fund.registrationForm || fund.secForm) && (
                <span
                  style={{
                    ...MONO,
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "3px 8px",
                    borderRadius: 4,
                    background: "rgba(74, 124, 255, 0.18)",
                    color: "#93c5fd",
                    border: "1px solid rgba(74, 124, 255, 0.35)",
                  }}
                >
                  {[fund.secForm, fund.registrationForm].filter(Boolean).join(" · ")}
                </span>
              )}
              {stpPipeline && (
                <button
                  onClick={() => setShowStpSettings(true)}
                  title="Edit multi-tier template, unit scale, rounding, SOI grouping & brand colors"
                  style={{
                    ...SANS,
                    fontSize: 11,
                    fontWeight: 700,
                    padding: "4px 10px",
                    borderRadius: 5,
                    background: "rgba(99, 102, 241, 0.25)",
                    color: "#e0e7ff",
                    border: "1px solid rgba(165, 180, 252, 0.45)",
                    cursor: "pointer",
                    whiteSpace: "nowrap",
                  }}
                >
                  ⚙ Template &amp; STP ({stpPipeline.formatting.unit_scale})
                </button>
              )}
            </div>
          ) : (
            <SlaPill daysLeft={fund.sla_days} />
          )}

          {!isReal && blockedFunds.length > 0 && (
            <button
              onClick={handleNextFund}
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 700,
                padding: "4px 12px",
                borderRadius: 20,
                background: T.warnBg,
                color: T.warnBase,
                border: `1px solid ${T.warnBorder}`,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 6,
                marginLeft: 12,
              }}
            >
              Next Blocked Fund <span>→</span>
            </button>
          )}
          {returnToGlobal && (
            <button
              onClick={returnToGlobal}
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 700,
                padding: "4px 12px",
                borderRadius: 20,
                background: T.aiBg,
                color: T.aiBase,
                border: `1px solid ${T.aiBorder}`,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 6,
                marginLeft: 12,
              }}
            >
              ← Global Exceptions
            </button>
          )}
        </div>
        <ApprovalWaterfallBar
          fund={fund}
          approval={approval}
          exceptions={exceptions}
          currentUser={currentUser}
          onSubmit={onSubmit}
          onApprove={onApprove}
          onOpenPdf={
            isReal
              ? () => {
                  if (!downloadingPdf) handleDownloadRealPdf();
                }
              : () => setShowFundPdf(true)
          }
        />
      </div>

      <div
        style={{
          background: T.cardBg,
          borderBottom: `1px solid ${T.border}`,
          padding: "0 16px",
          display: "flex",
          flexWrap: "wrap",
          gap: 0,
          flexShrink: 0,
        }}
      >
        {TABS.map((t: any) => (
          <React.Fragment key={t.key}>
            <button
              onClick={() => setTab(t.key)}
              style={{
                ...SANS,
                padding: "10px 10px",
                fontSize: 11.5,
                fontWeight: tab === t.key ? 700 : t.accent ? 600 : 500,
                color:
                  tab === t.key
                    ? T.actionBase
                    : t.slice2
                      ? "#94a3b8"
                      : t.accent
                        ? T.aiBase
                        : T.textMuted,
                background: "none",
                border: "none",
                borderBottom: tab === t.key ? `2px solid ${T.actionBase}` : "2px solid transparent",
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
                whiteSpace: "nowrap",
                transition: "color 0.2s",
              }}
            >
              {t.label}
            </button>
            {t.dividerAfter && (
              <div style={{ width: 1, height: 18, background: T.border, alignSelf: "center", margin: "0 6px", flexShrink: 0 }} />
            )}
          </React.Fragment>
        ))}
      </div>

      <div style={{ flex: 1, overflow: "hidden", display: "flex", flexDirection: "column", minHeight: 0 }}>
        {isReal && workspaceError && (tab === "statements" || tab === "footnotes") ? (
          <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
            <div style={{ maxWidth: 480, textAlign: "center", background: T.cardBg, border: `1px solid ${T.errorBorder}`, borderRadius: 12, padding: 28 }}>
              <div style={{ fontSize: 28, marginBottom: 10 }}>⚠️</div>
              <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
                Unable to Load Fund Workspace
              </div>
              <div style={{ ...SANS, fontSize: 12.5, color: T.errorBase, marginBottom: 18 }}>
                {workspaceErrObj instanceof Error ? workspaceErrObj.message : "Failed to fetch fund statements and footnotes from the API."}
              </div>
              <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
                <button
                  onClick={() => refetchWorkspace()}
                  style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "8px 16px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
                >
                  ↻ Retry
                </button>
                {onRequireRelogin && (
                  <button
                    onClick={onRequireRelogin}
                    style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "8px 16px", borderRadius: 6, border: `1px solid ${T.border}`, background: "#fff", color: T.textPrimary, cursor: "pointer" }}
                  >
                    Sign In Again
                  </button>
                )}
              </div>
            </div>
          </div>
        ) : isReal && SLICE2_TABS.has(tab) ? (
          <Slice2PendingState tabKey={tab} fund={fund} onJumpToTab={(t) => setTab(t)} />
        ) : (
          <>
            {tab === "exceptions" && (
              <ExceptionsTab
                exceptions={exceptions}
                approval={approval}
                onResolve={onResolve}
                onReopen={onReopen}
                onUpdate={onUpdate}
                onAddThread={onAddThread}
                currentUserId={currentUser.id}
                onSubmit={onSubmit}
                demoActiveExcId={demoActiveExcId}
                demoTypingText={demoTypingText}
                demoShouldSubmit={demoShouldSubmit}
              />
            )}
            {tab === "ai_log" && <AIDecisionLogTab />}
            {tab === "explorer" &&
              (isReal ? (
                <RealDataExplorerView
                  fundId={fund.dbId}
                  pipeline={stpPipeline ?? null}
                  loading={stpLoading}
                  onPipelineMutated={handleStpMutated}
                  onOpenSettings={() => setShowStpSettings(true)}
                  onJumpToTab={(t) => setTab(t)}
                />
              ) : (
                <DataExplorerTab masterFeeds={masterFeeds} onUpdateFeedRecord={onUpdateFeedRecord} />
              ))}
            {tab === "journals" && (
              <JournalEntriesTab
                fund={fund}
                fundSeeds={fundSeeds}
                masterFeeds={masterFeeds}
                currentUser={currentUser}
                onPostJE={() => {}}
              />
            )}
            {tab === "workpapers" &&
              (isReal ? (
                <RealWorkpapersView
                  fundId={fund.dbId}
                  pipeline={stpPipeline ?? null}
                  loading={stpLoading}
                  onPipelineMutated={handleStpMutated}
                  onJumpToTab={(t) => setTab(t)}
                />
              ) : (
                <WorkpapersTab
                  fund={fund}
                  masterFeeds={masterFeeds}
                  sharedTemplates={sharedTemplates}
                  onTemplatesChange={setSharedTemplates}
                />
              ))}
            {tab === "cross_checks" &&
              (isReal ? (
                <RealCrossChecksView
                  fundId={fund.dbId}
                  pipeline={stpPipeline ?? null}
                  loading={stpLoading}
                  onPipelineMutated={handleStpMutated}
                />
              ) : (
                <CrossChecksTab currentUser={currentUser} />
              ))}
            {tab === "lpa_terms" && <LpaVerificationTab />}
            {tab === "statements" && (
              <FinancialStatementsTab
                fund={fund}
                fxOverrideActive={fxOverrideActive}
                exceptions={exceptions}
                realPrimaryDocument={primaryDoc}
                realLoading={workspaceLoading}
                onOpenPublishing={() => setTab("publishing")}
                onDownloadPdf={isReal ? handleDownloadRealPdf : undefined}
                onOpenSettings={isReal && stpPipeline ? () => setShowStpSettings(true) : undefined}
                templateName={stpPipeline?.effective_template_name}
              />
            )}
            {tab === "footnotes" && (
              <FootnoteEditorTab
                fund={fund}
                templates={sharedTemplates}
                realPrimaryDocument={primaryDoc}
                realLoading={workspaceLoading}
                onOpenPublishing={() => setTab("publishing")}
              />
            )}
            {tab === "publishing" &&
              (isReal ? (
                <SidewinderWorkspace
                  scopedFundId={fund.dbId}
                  initialDocumentId={publishDocId}
                  embedded={true}
                  onGoToOnboarding={() => (onOpenOnboarding ? onOpenOnboarding() : onBack())}
                />
              ) : (
                <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
                  <div style={{ maxWidth: 480, textAlign: "center", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28 }}>
                    <div style={{ fontSize: 32, marginBottom: 10 }}>📄</div>
                    <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
                      Sidewinder Live Publishing Requires API Sign-In
                    </div>
                    <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 18 }}>
                      You are viewing Offline Prototype mock data. Sign in to the Torrance API to compile live Typst pages, edit Notes &amp; Style Libraries, and export print-ready PDFs in Sidewinder.
                    </div>
                    <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
                      <button
                        onClick={() => setShowFundPdf(true)}
                        style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "8px 16px", borderRadius: 6, border: `1px solid ${T.border}`, background: "#fff", color: T.textPrimary, cursor: "pointer" }}
                      >
                        Preview Prototype PDF
                      </button>
                      {onRequireRelogin && (
                        <button
                          onClick={onRequireRelogin}
                          style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "8px 16px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
                        >
                          Sign In to Torrance API →
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))}
          </>
        )}
      </div>

      {isReal && showStpSettings && stpPipeline && (
        <RealStpSettingsDrawer
          fundId={fund.dbId}
          pipeline={stpPipeline}
          onClose={() => setShowStpSettings(false)}
          onApplied={(summary) => {
            if (summary.primary_document_id) {
              setPublishDocId(summary.primary_document_id);
            }
            handleStpMutated();
          }}
          onJumpToTab={(t) => setTab(t)}
        />
      )}

      {!isReal && showFundPdf && (
        <PdfModal
          onClose={() => setShowFundPdf(false)}
          fund={fund}
          resolvedExceptions={exceptions.filter((e: any) => e.status === "resolved")}
        />
      )}
    </div>
  );
}
