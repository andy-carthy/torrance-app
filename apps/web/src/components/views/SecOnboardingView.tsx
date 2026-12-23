import React, { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { T, MONO, SANS } from "../../theme/tokens";
import { apiClient, getStoredAccessToken } from "../../lib/api";
import { stpApi, type StpFundGroup, type StpReportTemplate } from "../../lib/stpApi";
import { BulkStagingGrid } from "./BulkStagingGrid";
import {
  getFormatBadgeStyle,
  type BatchOnboardingResult,
  type BulkInspectResponse,
  type BulkJobStatus,
  type EditableBulkFund,
  type FilingCategory,
  type InspectResult,
  type OnboardingSource,
  type WizardStep,
} from "./onboardingTypes";

const WIZARD_STEPS: { step: WizardStep; title: string; subtitle: string }[] = [
  { step: 1, title: "Choose Source", subtitle: "SEC EDGAR or Bulk Upload" },
  { step: 2, title: "Intake & Scan", subtitle: "Filing or 100+ Docs / Raw CSVs" },
  { step: 3, title: "Group, Template & Review", subtitle: "Segregation, Types & STP Setup" },
  { step: 4, title: "Onboard & Monitor", subtitle: "Live STP Progress & Results" },
];

export function SecOnboardingView({
  onOpenSidewinder,
  onBackToDashboard,
  onOpenFundWorkspace,
}: {
  onOpenSidewinder: (documentId: string) => void;
  onBackToDashboard?: () => void;
  onOpenFundWorkspace?: (fundDbId: string, tab?: string, docId?: string) => void;
}) {
  const qc = useQueryClient();

  // Unified 4-Step Wizard State
  const [step, setStep] = useState<WizardStep>(1);
  const [source, setSource] = useState<OnboardingSource | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Slice 2 STP Binding State: Segregated Client Group + Multi-Tier Template
  const [selectedFundGroupId, setSelectedFundGroupId] = useState<string>("");
  const [newFundGroupName, setNewFundGroupName] = useState<string>("");
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>("");
  const [autoCreateGroupTemplate, setAutoCreateGroupTemplate] = useState<boolean>(true);
  const [downloadingSampleZip, setDownloadingSampleZip] = useState<boolean>(false);

  // SEC EDGAR State (Steps 2 -> 3 -> 4)
  const [cikInput, setCikInput] = useState("0000842790");
  const [categoryFilter, setCategoryFilter] = useState<"ALL" | FilingCategory>("ALL");
  const [lookupResult, setLookupResult] = useState<any | null>(null);
  const [lookupLoading, setLookupLoading] = useState(false);
  const [inspectingSecKey, setInspectingSecKey] = useState<string | null>(null);
  const [secInspectResult, setSecInspectResult] = useState<InspectResult | null>(null);
  const [selectedSecIndices, setSelectedSecIndices] = useState<number[]>([]);
  const [buildTsrPerClass, setBuildTsrPerClass] = useState(true);
  const [executingSecBatch, setExecutingSecBatch] = useState(false);
  const [secBatchSummary, setSecBatchSummary] = useState<BatchOnboardingResult | null>(null);

  // Bulk Document Upload State (Steps 2 -> 3 -> 4)
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [defaultSponsor, setDefaultSponsor] = useState("");
  const [defaultReportDate, setDefaultReportDate] = useState("2025-12-31");
  const [defaultPubMode, setDefaultPubMode] = useState<"" | "FULL" | "SIDEWINDER_STANDALONE">("");
  const [scanningBatch, setScanningBatch] = useState(false);

  const [bulkBatchId, setBulkBatchId] = useState<string | null>(null);
  const [bulkTotalFiles, setBulkTotalFiles] = useState(0);
  const [bulkWarnings, setBulkWarnings] = useState<string[]>([]);
  const [bulkRows, setBulkRows] = useState<EditableBulkFund[]>([]);

  const [startingBulkJob, setStartingBulkJob] = useState(false);
  const [bulkJob, setBulkJob] = useState<BulkJobStatus | null>(null);
  const [jobFilter, setJobFilter] = useState<"ALL" | "COMPLETED" | "ACTIVE" | "FAILED">("ALL");

  const { data: fundGroups = [] } = useQuery<StpFundGroup[]>({
    queryKey: ["stp-fund-groups"],
    queryFn: () => stpApi.listFundGroups(),
  });

  const { data: availableTemplates = [] } = useQuery<StpReportTemplate[]>({
    queryKey: ["stp-templates", selectedFundGroupId],
    queryFn: () => stpApi.listTemplates(selectedFundGroupId || undefined),
  });

  const { data: samples = [] } = useQuery({
    queryKey: ["sec-samples"],
    queryFn: async () => {
      const { data } = await apiClient.GET("/api/v1/onboarding/sec/samples");
      return data ?? [];
    },
    enabled: source === "sec",
  });

  // Live poll async bulk job in Step 4 while RUNNING
  useEffect(() => {
    if (!bulkJob || bulkJob.status !== "RUNNING") return;
    const token = getStoredAccessToken();
    const base = import.meta.env.VITE_API_BASE_URL ?? "";
    const timer = window.setInterval(async () => {
      try {
        const resp = await fetch(`${base}/api/v1/onboarding/batches/${bulkJob.job_id}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!resp.ok) return;
        const latest = (await resp.json()) as BulkJobStatus;
        setBulkJob(latest);
        if (latest.status !== "RUNNING") {
          window.clearInterval(timer);
          await qc.invalidateQueries({ queryKey: ["funds"] });
          await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
          await qc.invalidateQueries({ queryKey: ["stp-fund-groups"] });
          await qc.invalidateQueries({ queryKey: ["stp-templates"] });
          await qc.invalidateQueries({ queryKey: ["stp-feeds"] });
        }
      } catch {
        // transient network hiccup; keep polling
      }
    }, 800);
    return () => window.clearInterval(timer);
  }, [bulkJob?.job_id, bulkJob?.status, qc]);

  const resetWizard = () => {
    setStep(1);
    setSource(null);
    setErrorBanner(null);
    setSelectedFundGroupId("");
    setNewFundGroupName("");
    setSelectedTemplateId("");
    setAutoCreateGroupTemplate(true);
    setSecInspectResult(null);
    setSecBatchSummary(null);
    setUploadFiles([]);
    setBulkBatchId(null);
    setBulkRows([]);
    setBulkWarnings([]);
    setBulkJob(null);
  };

  const selectSourceAndAdvance = (chosen: OnboardingSource) => {
    setSource(chosen);
    setErrorBanner(null);
    setStep(2);
  };

  // --- SEC Handlers ---
  const handleSecLookup = async (overrideCik?: string) => {
    const targetCik = (overrideCik ?? cikInput).trim();
    if (!targetCik) return;
    setCikInput(targetCik);
    setLookupLoading(true);
    setErrorBanner(null);
    try {
      const { data, error } = await apiClient.GET("/api/v1/onboarding/sec/lookup", {
        params: {
          query: {
            cik: targetCik,
            category: categoryFilter === "ALL" ? undefined : categoryFilter,
          },
        },
      });
      if (error || !data) {
        setErrorBanner(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "SEC lookup failed. Verify the CIK and try again."
        );
        setLookupResult(null);
      } else {
        setLookupResult(data);
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Unable to reach Torrance API.");
    } finally {
      setLookupLoading(false);
    }
  };

  const handleAnalyzeSecFiling = async (
    cik: string,
    filingCategory: FilingCategory,
    accessionNumber?: string
  ) => {
    const busyKey = accessionNumber || filingCategory;
    setInspectingSecKey(busyKey);
    setErrorBanner(null);
    try {
      const { data, error } = await apiClient.GET("/api/v1/onboarding/sec/inspect", {
        params: {
          query: {
            cik,
            accession_number: accessionNumber ?? undefined,
            category: filingCategory,
          },
        },
      });
      if (error || !data) {
        setErrorBanner(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "Failed to analyze SEC filing structure."
        );
      } else {
        const res = data as InspectResult;
        setSecInspectResult(res);
        setSelectedSecIndices(res.funds.map((f) => f.index));
        setBuildTsrPerClass(res.will_build_tsr);
        setStep(3);
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Unexpected error analyzing SEC filing.");
    } finally {
      setInspectingSecKey(null);
    }
  };

  const toggleSecFundIndex = (idx: number) => {
    setSelectedSecIndices((prev) =>
      prev.includes(idx) ? prev.filter((i) => i !== idx) : [...prev, idx].sort((a, b) => a - b)
    );
  };

  const handleConfirmSecBatch = async () => {
    if (!secInspectResult || selectedSecIndices.length === 0) return;
    setExecutingSecBatch(true);
    setErrorBanner(null);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/sec/import-batch`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          cik: secInspectResult.cik,
          filing_category: secInspectResult.filing_category,
          accession_number: secInspectResult.accession_number,
          fund_indices: selectedSecIndices,
          build_tsr_per_class: buildTsrPerClass,
          fund_group_id: selectedFundGroupId || null,
          new_fund_group_name: !selectedFundGroupId && newFundGroupName.trim() ? newFundGroupName.trim() : null,
          template_id: selectedTemplateId || null,
          auto_create_group_template: autoCreateGroupTemplate,
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data) {
        setErrorBanner(
          typeof data?.detail === "string"
            ? data.detail
            : "Failed to onboard selected SEC funds."
        );
      } else {
        setSecBatchSummary(data as BatchOnboardingResult);
        setStep(4);
        await qc.invalidateQueries({ queryKey: ["funds"] });
        await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
        await qc.invalidateQueries({ queryKey: ["stp-fund-groups"] });
        await qc.invalidateQueries({ queryKey: ["stp-templates"] });
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Unexpected error during SEC batch onboarding.");
    } finally {
      setExecutingSecBatch(false);
    }
  };

  // --- Bulk Upload Handlers ---
  const appendBulkFiles = (incoming: FileList | File[]) => {
    const allowed = [".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".zip"];
    const valid: File[] = [];
    const rejected: string[] = [];
    Array.from(incoming).forEach((f) => {
      const low = f.name.toLowerCase();
      if (allowed.some((ext) => low.endsWith(ext))) {
        valid.push(f);
      } else {
        rejected.push(f.name);
      }
    });
    if (rejected.length > 0) {
      setErrorBanner(
        `Skipped unsupported file(s): ${rejected.slice(0, 5).join(", ")}. Supported: .pdf, .docx, .xlsx, .xlsm, .csv, .zip.`
      );
    } else {
      setErrorBanner(null);
    }
    if (valid.length > 0) {
      setUploadFiles((prev) => {
        const seen = new Set(prev.map((p) => `${p.name}:${p.size}`));
        const next = [...prev];
        valid.forEach((f) => {
          const k = `${f.name}:${f.size}`;
          if (!seen.has(k)) {
            next.push(f);
            seen.add(k);
          }
        });
        return next;
      });
    }
  };

  const handleDownloadAndQueueSampleZip = async () => {
    setDownloadingSampleZip(true);
    setErrorBanner(null);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/documents/sample-stp-zip`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) {
        setErrorBanner("Unable to generate sample STP ZIP archive.");
        return;
      }
      const blob = await resp.blob();
      const sampleFile = new File([blob], "kestrel_credit_3_funds_stp.zip", {
        type: "application/zip",
      });
      appendBulkFiles([sampleFile]);
      if (!defaultSponsor.trim()) {
        setDefaultSponsor("Kestrel Credit Advisors");
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Failed to load sample STP ZIP.");
    } finally {
      setDownloadingSampleZip(false);
    }
  };

  const fileQueueStats = useMemo(() => {
    let totalBytes = 0;
    const byFormat: Record<string, number> = {};
    uploadFiles.forEach((f) => {
      totalBytes += f.size;
      const fmt = getFormatBadgeStyle(f.name).label;
      byFormat[fmt] = (byFormat[fmt] || 0) + 1;
    });
    return { totalBytes, byFormat };
  }, [uploadFiles]);

  const handleScanBulkBatch = async () => {
    if (uploadFiles.length === 0) return;
    setScanningBatch(true);
    setErrorBanner(null);
    try {
      const fd = new FormData();
      if (defaultSponsor.trim()) fd.append("default_client_name", defaultSponsor.trim());
      if (defaultReportDate) fd.append("default_report_date", defaultReportDate);
      if (defaultPubMode) fd.append("default_publishing_mode", defaultPubMode);
      uploadFiles.forEach((f) => fd.append("files", f));

      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/documents/inspect-batch`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: fd,
      });
      const json = await resp.json();
      if (!resp.ok) {
        setErrorBanner(
          typeof json?.detail === "string"
            ? json.detail
            : "Unable to scan uploaded files. Verify the file formats and try again."
        );
      } else {
        const data = json as BulkInspectResponse;
        setBulkBatchId(data.batch_id);
        setBulkTotalFiles(data.total_files_received);
        setBulkWarnings(data.warnings || []);
        setBulkRows(
          data.funds.map((f) => ({
            ...f,
            included: true,
            fund_code: "",
            overridden: false,
            confirmed: !f.needs_review,
            original_regime: f.regulatory_regime,
            original_structure: f.fund_structure,
          }))
        );
        setStep(3);
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Failed to scan uploaded batch.");
    } finally {
      setScanningBatch(false);
    }
  };

  const handleExecuteBulkBatch = async () => {
    const includedRows = bulkRows.filter((r) => r.included);
    if (!bulkBatchId || includedRows.length === 0) return;
    setStartingBulkJob(true);
    setErrorBanner(null);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/documents/execute-batch`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          batch_id: bulkBatchId,
          fund_group_id: selectedFundGroupId || null,
          new_fund_group_name: !selectedFundGroupId && newFundGroupName.trim() ? newFundGroupName.trim() : null,
          template_id: selectedTemplateId || null,
          auto_create_group_template: autoCreateGroupTemplate,
          funds: includedRows.map((r) => ({
            item_id: r.item_id,
            fund_name: r.fund_name.trim() || "Untitled Fund",
            client_name: r.client_name.trim() || null,
            fund_code: r.fund_code.trim() || null,
            regulatory_regime: r.regulatory_regime,
            fund_structure: r.fund_structure,
            document_purpose: r.document_purpose,
            accounting_standard: r.accounting_standard,
            base_currency: r.base_currency,
            publishing_mode: r.publishing_mode,
            report_date: r.report_date || defaultReportDate || null,
            detected_unit_scale: r.detected_unit_scale || "EXACT",
            files: r.files.map((fs) => ({
              file_id: fs.file_id,
              sheet_names: fs.sheet_names ?? null,
              page_range: fs.page_range ?? null,
              file_role: fs.file_role ?? null,
            })),
          })),
        }),
      });
      const json = await resp.json();
      if (!resp.ok) {
        setErrorBanner(
          typeof json?.detail === "string"
            ? json.detail
            : "Failed to launch bulk onboarding job."
        );
      } else {
        setBulkJob(json as BulkJobStatus);
        setJobFilter("ALL");
        setStep(4);
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Unexpected error starting batch job.");
    } finally {
      setStartingBulkJob(false);
    }
  };

  const handleRetryFailedBulk = async () => {
    if (!bulkJob) return;
    setErrorBanner(null);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/batches/${bulkJob.job_id}/retry-failed`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (resp.ok) {
        setBulkJob((await resp.json()) as BulkJobStatus);
      }
    } catch (err: any) {
      setErrorBanner(err?.message || "Failed to retry failed funds.");
    }
  };

  const selectedSecTsrCount = secInspectResult
    ? secInspectResult.funds
        .filter((f) => selectedSecIndices.includes(f.index))
        .reduce((acc, f) => acc + f.share_classes.length, 0)
    : 0;

  const filteredJobItems = useMemo(() => {
    if (!bulkJob) return [];
    return bulkJob.items.filter((it) => {
      if (jobFilter === "COMPLETED") return it.status === "COMPLETED";
      if (jobFilter === "FAILED") return it.status === "FAILED";
      if (jobFilter === "ACTIVE") return it.status === "QUEUED" || it.status === "PROCESSING";
      return true;
    });
  }, [bulkJob, jobFilter]);

  const jobProgressPct = bulkJob
    ? Math.round(
        ((bulkJob.completed_funds + bulkJob.failed_funds) / Math.max(1, bulkJob.total_funds)) * 100
      )
    : 0;

  const firstCompletedBulk = bulkJob?.items.find((it) => it.status === "COMPLETED" && it.result);

  return (
    <div style={{ padding: "24px 32px", maxWidth: 1280, margin: "0 auto" }}>
      {/* Top Header */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          marginBottom: 18,
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div>
          {onBackToDashboard && (
            <button
              onClick={onBackToDashboard}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 600,
                color: T.actionBase,
                background: "none",
                border: "none",
                padding: 0,
                marginBottom: 6,
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
              }}
            >
              ← Back to Fund Dashboard
            </button>
          )}
          <div style={{ ...SANS, fontSize: 21, fontWeight: 700, color: T.textPrimary }}>
            Fund Onboarding Wizard
          </div>
          <div style={{ ...SANS, fontSize: 13, color: T.textMuted, marginTop: 3 }}>
            Onboard 1 to 100+ funds via live SEC EDGAR filings or bulk PDF, Word, Excel & ZIP uploads with automatic fund-type detection.
          </div>
        </div>

        {step > 1 && bulkJob?.status !== "RUNNING" && (
          <button
            type="button"
            onClick={resetWizard}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 600,
              padding: "7px 14px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              background: T.cardBg,
              color: T.textPrimary,
              cursor: "pointer",
            }}
          >
            ↺ Start New Onboarding
          </button>
        )}
      </div>

      {/* 4-Step Progress Stepper */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 10,
          marginBottom: 22,
        }}
      >
        {WIZARD_STEPS.map((ws) => {
          const isActive = step === ws.step;
          const isCompleted = step > ws.step;
          const canJumpBack =
            isCompleted &&
            ws.step < 4 &&
            bulkJob?.status !== "RUNNING" &&
            !executingSecBatch &&
            !scanningBatch;
          return (
            <button
              key={ws.step}
              type="button"
              disabled={!canJumpBack}
              onClick={() => canJumpBack && setStep(ws.step)}
              style={{
                textAlign: "left",
                padding: "11px 14px",
                borderRadius: 9,
                border: `1.5px solid ${
                  isActive ? T.actionBase : isCompleted ? T.okBorder : T.border
                }`,
                background: isActive ? T.actionBg : isCompleted ? T.okBg : T.cardBg,
                cursor: canJumpBack ? "pointer" : "default",
                display: "flex",
                alignItems: "center",
                gap: 11,
                transition: "all 0.15s",
              }}
            >
              <div
                style={{
                  ...MONO,
                  width: 26,
                  height: 26,
                  borderRadius: "50%",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 12,
                  fontWeight: 700,
                  flexShrink: 0,
                  background: isActive ? T.actionBase : isCompleted ? T.okBase : T.appBg,
                  color: isActive || isCompleted ? "#fff" : T.textMuted,
                  border: !isActive && !isCompleted ? `1px solid ${T.border}` : "none",
                }}
              >
                {isCompleted ? "✓" : ws.step}
              </div>
              <div style={{ minWidth: 0 }}>
                <div
                  style={{
                    ...SANS,
                    fontSize: 12.5,
                    fontWeight: 700,
                    color: isActive ? T.actionBase : isCompleted ? T.okBase : T.textPrimary,
                  }}
                >
                  {ws.title}
                </div>
                <div
                  style={{
                    ...SANS,
                    fontSize: 10.5,
                    color: T.textMuted,
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {ws.subtitle}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {/* Global Error Banner */}
      {errorBanner && (
        <div
          style={{
            background: T.errorBg,
            border: `1px solid ${T.errorBorder}`,
            color: T.errorBase,
            borderRadius: 8,
            padding: "12px 16px",
            marginBottom: 16,
            ...SANS,
            fontSize: 12.5,
            fontWeight: 600,
          }}
        >
          ✕ {errorBanner}
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 1: CHOOSE SOURCE (SEC EDGAR vs BULK FILE UPLOAD)             */}
      {/* ================================================================= */}
      {step === 1 && (
        <div className="fade-in">
          <div style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.textPrimary, marginBottom: 4 }}>
            How are you onboarding funds today?
          </div>
          <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 18 }}>
            Choose live SEC EDGAR extraction for U.S. 1940 Act registered funds, or bulk multi-file upload for Private, Offshore, Institutional, and Registered funds.
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
              gap: 18,
            }}
          >
            {/* Card 1: SEC EDGAR Live Pull */}
            <div
              onClick={() => selectSourceAndAdvance("sec")}
              style={{
                background: T.cardBg,
                border: `1.5px solid ${T.border}`,
                borderRadius: 12,
                padding: 24,
                cursor: "pointer",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                transition: "all 0.15s",
                boxShadow: "0 2px 6px rgba(15, 23, 42, 0.04)",
              }}
            >
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                  <span style={{ fontSize: 28 }}>🏛️</span>
                  <span
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "3px 8px",
                      borderRadius: 4,
                      background: T.okBg,
                      color: T.okBase,
                      border: `1px solid ${T.okBorder}`,
                    }}
                  >
                    1940 ACT · LIVE EDGAR
                  </span>
                </div>
                <div style={{ ...SANS, fontSize: 17, fontWeight: 700, color: T.textPrimary }}>
                  Pull from SEC EDGAR
                </div>
                <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginTop: 6, lineHeight: 1.55 }}>
                  Look up any U.S. registered trust or fund by CIK and automatically harvest latest{" "}
                  <strong>N-CSR / N-CSRS</strong> or <strong>Prospectus (485BPOS / N-1A / N-2)</strong> filings.
                </div>
                <ul style={{ ...SANS, fontSize: 12, color: T.textPrimary, marginTop: 14, paddingLeft: 18, lineHeight: 1.7 }}>
                  <li>Auto-discovers every fund / series inside a combined trust filing</li>
                  <li>Extracts GAAP statements, Notes Library & dynamic monikers</li>
                  <li>Automatically builds per-class Rule 30e-1 TSRs for N-1A filers</li>
                </ul>
              </div>
              <div style={{ marginTop: 18 }}>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    selectSourceAndAdvance("sec");
                  }}
                  style={{
                    ...SANS,
                    width: "100%",
                    fontSize: 13,
                    fontWeight: 700,
                    padding: "10px 16px",
                    borderRadius: 7,
                    border: "none",
                    background: T.navyHeader,
                    color: "#fff",
                    cursor: "pointer",
                  }}
                >
                  Continue with SEC EDGAR Live Pull →
                </button>
              </div>
            </div>

            {/* Card 2: Bulk Multi-File Upload */}
            <div
              onClick={() => selectSourceAndAdvance("upload")}
              style={{
                background: T.cardBg,
                border: `1.5px solid ${T.actionBase}`,
                borderRadius: 12,
                padding: 24,
                cursor: "pointer",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                transition: "all 0.15s",
                boxShadow: "0 4px 12px rgba(37, 99, 235, 0.08)",
              }}
            >
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                  <span style={{ fontSize: 28 }}>📦</span>
                  <div style={{ display: "flex", gap: 4 }}>
                    {["PDF", "WORD", "EXCEL", "ZIP"].map((fmt) => {
                      const st = getFormatBadgeStyle(fmt);
                      return (
                        <span
                          key={fmt}
                          style={{
                            ...MONO,
                            fontSize: 9.5,
                            fontWeight: 700,
                            padding: "2px 6px",
                            borderRadius: 4,
                            background: st.bg,
                            color: st.color,
                            border: `1px solid ${st.border}`,
                          }}
                        >
                          {st.label}
                        </span>
                      );
                    })}
                  </div>
                </div>
                <div style={{ ...SANS, fontSize: 17, fontWeight: 700, color: T.textPrimary }}>
                  Bulk Document Upload (1–100+ Funds)
                </div>
                <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginTop: 6, lineHeight: 1.55 }}>
                  Upload multiple <strong>PDF, Word (.docx), Excel (.xlsx / .xlsm)</strong> files or{" "}
                  <strong>ZIP archives</strong> in one go — built for Exempt Private, Offshore, Institutional & Registered funds.
                </div>
                <ul style={{ ...SANS, fontSize: 12, color: T.textPrimary, marginTop: 14, paddingLeft: 18, lineHeight: 1.7 }}>
                  <li>Auto-pairs Excel + PDF/Word files & splits multi-fund workbooks/PDFs</li>
                  <li>Auto-detects fund type, regulatory regime, GAAP/IFRS & currency with confidence scores</li>
                  <li>Confirm or bulk-override classifications, then onboard 100+ funds asynchronously</li>
                </ul>
              </div>
              <div style={{ marginTop: 18 }}>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    selectSourceAndAdvance("upload");
                  }}
                  className="glow-btn"
                  style={{
                    ...SANS,
                    width: "100%",
                    fontSize: 13,
                    fontWeight: 700,
                    padding: "10px 16px",
                    borderRadius: 7,
                    border: "none",
                    background: T.actionBase,
                    color: "#fff",
                    cursor: "pointer",
                  }}
                >
                  Continue with Bulk Document Upload →
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 2A: SEC EDGAR LOOKUP & FILING SELECTION                      */}
      {/* ================================================================= */}
      {step === 2 && source === "sec" && (
        <div className="fade-in">
          <div
            style={{
              background: T.cardBg,
              border: `1px solid ${T.border}`,
              borderRadius: 10,
              padding: 20,
              marginBottom: 18,
            }}
          >
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
              <input
                type="text"
                value={cikInput}
                onChange={(e) => setCikInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSecLookup()}
                placeholder="Enter SEC CIK (e.g. 0000842790)"
                style={{
                  ...MONO,
                  flex: "1 1 240px",
                  padding: "9px 12px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 13,
                }}
              />
              <select
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value as any)}
                style={{
                  ...SANS,
                  padding: "9px 12px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12,
                  cursor: "pointer",
                }}
              >
                <option value="ALL">All (N-CSR & Prospectus)</option>
                <option value="N_CSR">N-CSR / N-CSRS (Shareholder Reports)</option>
                <option value="PROSPECTUS">Prospectus (485BPOS / 497 / N-1A / N-2)</option>
              </select>
              <button
                type="button"
                onClick={() => handleSecLookup()}
                disabled={lookupLoading}
                style={{
                  ...SANS,
                  fontSize: 12,
                  fontWeight: 700,
                  padding: "9px 18px",
                  borderRadius: 6,
                  border: "none",
                  background: T.actionBase,
                  color: "#fff",
                  cursor: lookupLoading ? "wait" : "pointer",
                }}
              >
                {lookupLoading ? "Searching EDGAR..." : "Lookup on SEC EDGAR"}
              </button>
            </div>

            {samples.length > 0 && (
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 12 }}>
                <span style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                  Quick CIKs:
                </span>
                {samples.map((s) => (
                  <button
                    key={s.cik}
                    type="button"
                    onClick={() => handleSecLookup(s.cik)}
                    style={{
                      ...SANS,
                      fontSize: 11,
                      padding: "4px 10px",
                      borderRadius: 16,
                      border: `1px solid ${T.border}`,
                      background: T.appBg,
                      color: T.textPrimary,
                      cursor: "pointer",
                    }}
                  >
                    <strong>{s.name}</strong>{" "}
                    <span style={{ ...MONO, color: T.textMuted }}>{s.cik}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {lookupResult && (
            <div
              className="fade-in"
              style={{
                background: T.cardBg,
                border: `1px solid ${T.border}`,
                borderRadius: 10,
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  padding: "16px 20px",
                  background: T.navyHeader,
                  color: "#fff",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <span style={{ ...SANS, fontSize: 16, fontWeight: 700 }}>
                      {lookupResult.entity_name}
                    </span>
                    {lookupResult.registration_form && lookupResult.registration_form !== "UNKNOWN" && (
                      <span
                        style={{
                          ...MONO,
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "2px 8px",
                          borderRadius: 4,
                          background: "rgba(99,102,241,0.28)",
                          border: "1px solid rgba(165,180,252,0.5)",
                          color: "#e0e7ff",
                        }}
                      >
                        FORM {lookupResult.registration_form} FILER
                      </span>
                    )}
                  </div>
                  <div style={{ ...MONO, fontSize: 11, color: "#94a3b8", marginTop: 3 }}>
                    CIK {lookupResult.cik}
                    {lookupResult.sic_description ? ` · ${lookupResult.sic_description}` : ""}
                    {lookupResult.fiscal_year_end ? ` · FYE ${lookupResult.fiscal_year_end}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    disabled={!!inspectingSecKey}
                    onClick={() => handleAnalyzeSecFiling(lookupResult.cik, "N_CSR")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "none",
                      background: T.actionBase,
                      color: "#fff",
                      cursor: inspectingSecKey ? "wait" : "pointer",
                    }}
                  >
                    {inspectingSecKey === "N_CSR" ? "Scanning Latest N-CSR..." : "Scan Latest N-CSR →"}
                  </button>
                  <button
                    type="button"
                    disabled={!!inspectingSecKey}
                    onClick={() => handleAnalyzeSecFiling(lookupResult.cik, "PROSPECTUS")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "1px solid rgba(255,255,255,0.25)",
                      background: "rgba(255,255,255,0.1)",
                      color: "#fff",
                      cursor: inspectingSecKey ? "wait" : "pointer",
                    }}
                  >
                    {inspectingSecKey === "PROSPECTUS" ? "Scanning Prospectus..." : "Scan Latest Prospectus →"}
                  </button>
                </div>
              </div>

              <div style={{ overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                  <thead>
                    <tr style={{ background: T.appBg, borderBottom: `1px solid ${T.border}` }}>
                      {["Category", "Form", "Filed", "Report Date", "Accession", "Primary Doc", ""].map((h) => (
                        <th
                          key={h}
                          style={{
                            ...SANS,
                            fontSize: 10,
                            fontWeight: 700,
                            color: T.textMuted,
                            textTransform: "uppercase",
                            padding: "10px 14px",
                            textAlign: "left",
                          }}
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {lookupResult.filings.map((f: any) => {
                      const isPros = f.filing_category === "PROSPECTUS";
                      const scanning = inspectingSecKey === f.accession_number;
                      return (
                        <tr key={f.accession_number} style={{ borderBottom: `1px solid ${T.border}` }}>
                          <td style={{ padding: "10px 14px" }}>
                            <span
                              style={{
                                ...MONO,
                                fontSize: 10,
                                fontWeight: 700,
                                padding: "2px 8px",
                                borderRadius: 4,
                                background: isPros ? T.aiBg : T.okBg,
                                color: isPros ? T.aiBase : T.okBase,
                                border: `1px solid ${isPros ? T.aiBorder : T.okBorder}`,
                              }}
                            >
                              {isPros ? "PROSPECTUS" : "N-CSR"}
                            </span>
                          </td>
                          <td style={{ ...MONO, fontWeight: 700, padding: "10px 14px" }}>{f.form_type}</td>
                          <td style={{ ...MONO, padding: "10px 14px" }}>{f.filing_date || "—"}</td>
                          <td style={{ ...MONO, padding: "10px 14px", color: T.textMuted }}>
                            {f.report_date || "—"}
                          </td>
                          <td style={{ ...MONO, fontSize: 11, padding: "10px 14px", color: T.textMuted }}>
                            {f.accession_number}
                          </td>
                          <td style={{ ...MONO, fontSize: 11, padding: "10px 14px", maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            <a href={f.source_url} target="_blank" rel="noreferrer" style={{ color: T.actionBase, textDecoration: "none" }}>
                              {f.primary_document} ↗
                            </a>
                          </td>
                          <td style={{ padding: "10px 14px", textAlign: "right", whiteSpace: "nowrap" }}>
                            <button
                              type="button"
                              disabled={!!inspectingSecKey}
                              onClick={() => handleAnalyzeSecFiling(lookupResult.cik, f.filing_category, f.accession_number)}
                              style={{
                                ...SANS,
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "6px 12px",
                                borderRadius: 5,
                                border: "none",
                                background: scanning ? T.textMuted : T.actionBase,
                                color: "#fff",
                                cursor: inspectingSecKey ? "wait" : "pointer",
                              }}
                            >
                              {scanning ? "Scanning Filing..." : "Scan & Review Funds →"}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div style={{ marginTop: 14 }}>
            <button
              type="button"
              onClick={() => setStep(1)}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 600,
                padding: "7px 14px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                background: "#fff",
                color: T.textPrimary,
                cursor: "pointer",
              }}
            >
              ← Back to Source Selection
            </button>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 2B: BULK MULTI-FILE / ZIP DROPZONE + BATCH DEFAULTS          */}
      {/* ================================================================= */}
      {step === 2 && source === "upload" && (
        <div
          className="fade-in"
          style={{
            background: T.cardBg,
            border: `1px solid ${T.border}`,
            borderRadius: 10,
            padding: 24,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 12, marginBottom: 16 }}>
            <div>
              <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary }}>
                Upload Fund Documents (Single, 100+ Files, or ZIP Archive)
              </div>
              <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginTop: 3 }}>
                Torrance will unpack ZIP folders, pair matching Excel + PDF/Word files, split multi-fund workbooks/PDFs, and auto-detect each fund&apos;s regulatory regime & vehicle type for your review.
              </div>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              {["PDF", "WORD", "EXCEL", "ZIP"].map((fmt) => {
                const st = getFormatBadgeStyle(fmt);
                return (
                  <span
                    key={fmt}
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "3px 8px",
                      borderRadius: 4,
                      background: st.bg,
                      color: st.color,
                      border: `1px solid ${st.border}`,
                    }}
                  >
                    .{fmt === "EXCEL" ? "XLSX/XLSM" : fmt === "WORD" ? "DOCX" : fmt}
                  </span>
                );
              })}
            </div>
          </div>

          {/* Drag & Drop Multi-File Dropzone */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              if (e.dataTransfer.files?.length) {
                appendBulkFiles(e.dataTransfer.files);
              }
            }}
            style={{
              border: `2px dashed ${dragActive ? T.actionBase : T.border}`,
              borderRadius: 10,
              padding: "30px 20px",
              background: dragActive ? T.actionBg : "#fafbfc",
              textAlign: "center",
              transition: "all 0.15s",
              marginBottom: 18,
            }}
          >
            <div style={{ fontSize: 30, marginBottom: 8 }}>📂</div>
            <div style={{ ...SANS, fontSize: 14, fontWeight: 700, color: T.textPrimary }}>
              Drag &amp; drop up to 350 PDF, Word, Excel, CSV (Trial Balance / Holdings), or ZIP files here
            </div>
            <div style={{ ...SANS, fontSize: 12, color: T.textMuted, marginTop: 5, maxWidth: 700, marginInline: "auto" }}>
              Drop 100 funds at once via a <strong>.zip archive</strong> (one subfolder per fund) or flat files (e.g.,{" "}
              <code style={{ ...MONO, fontSize: 11 }}>Fund_TB.csv</code> +{" "}
              <code style={{ ...MONO, fontSize: 11 }}>Fund_Holdings.csv</code> +{" "}
              <code style={{ ...MONO, fontSize: 11 }}>Fund_Notes.docx</code>). Raw Trial Balance &amp; Holdings files automatically trigger{" "}
              <strong>live Straight-Through Processing</strong> into Statements, Workpapers, Cross-Checks &amp; Sidewinder Typst PDF!
            </div>
            <div style={{ marginTop: 14, display: "flex", justifyContent: "center", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <label
                htmlFor="bulk-upload-files"
                style={{
                  ...SANS,
                  display: "inline-block",
                  fontSize: 12.5,
                  fontWeight: 700,
                  padding: "8px 18px",
                  borderRadius: 6,
                  border: `1.5px solid ${T.actionBase}`,
                  background: "#fff",
                  color: T.actionBase,
                  cursor: "pointer",
                }}
              >
                + Select Files or ZIP Archive
              </label>
              <button
                type="button"
                disabled={downloadingSampleZip}
                onClick={handleDownloadAndQueueSampleZip}
                style={{
                  ...SANS,
                  fontSize: 12,
                  fontWeight: 700,
                  padding: "8px 14px",
                  borderRadius: 6,
                  border: `1px solid ${T.aiBorder}`,
                  background: T.aiBg,
                  color: T.aiBase,
                  cursor: downloadingSampleZip ? "wait" : "pointer",
                }}
              >
                {downloadingSampleZip
                  ? "Generating 3-Fund STP ZIP..."
                  : "⚡ Load 3-Fund Sample STP ZIP (TB + Holdings + Notes)"}
              </button>
              <input
                id="bulk-upload-files"
                type="file"
                accept=".pdf,.docx,.xlsx,.xlsm,.csv,.zip"
                multiple
                onChange={(e) => {
                  if (e.target.files?.length) {
                    appendBulkFiles(e.target.files);
                  }
                  e.target.value = "";
                }}
                style={{ display: "none" }}
              />
            </div>
          </div>

          {/* Queued Files Preview */}
          {uploadFiles.length > 0 && (
            <div
              style={{
                border: `1px solid ${T.border}`,
                borderRadius: 8,
                overflow: "hidden",
                marginBottom: 18,
              }}
            >
              <div
                style={{
                  padding: "9px 14px",
                  background: T.appBg,
                  borderBottom: `1px solid ${T.border}`,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ ...SANS, fontSize: 12, fontWeight: 700, color: T.textPrimary }}>
                    {uploadFiles.length} {uploadFiles.length === 1 ? "file" : "files"} queued
                  </span>
                  <span style={{ ...MONO, fontSize: 11, color: T.textMuted }}>
                    ({(fileQueueStats.totalBytes / (1024 * 1024)).toFixed(2)} MB)
                  </span>
                  {Object.entries(fileQueueStats.byFormat).map(([fmt, cnt]) => {
                    const st = getFormatBadgeStyle(fmt);
                    return (
                      <span
                        key={fmt}
                        style={{
                          ...MONO,
                          fontSize: 9.5,
                          fontWeight: 700,
                          padding: "2px 6px",
                          borderRadius: 4,
                          background: st.bg,
                          color: st.color,
                          border: `1px solid ${st.border}`,
                        }}
                      >
                        {cnt} {fmt}
                      </span>
                    );
                  })}
                </div>
                <button
                  type="button"
                  onClick={() => setUploadFiles([])}
                  style={{
                    ...SANS,
                    fontSize: 11,
                    fontWeight: 600,
                    color: T.errorBase,
                    background: "none",
                    border: "none",
                    cursor: "pointer",
                  }}
                >
                  Clear All
                </button>
              </div>
              <div style={{ maxHeight: 200, overflowY: "auto" }}>
                {uploadFiles.map((f, idx) => {
                  const st = getFormatBadgeStyle(f.name);
                  return (
                    <div
                      key={`${f.name}-${idx}`}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        padding: "7px 14px",
                        borderBottom: `1px solid ${T.border}`,
                        background: "#fff",
                        gap: 10,
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                        <span
                          style={{
                            ...MONO,
                            fontSize: 9.5,
                            fontWeight: 700,
                            padding: "2px 6px",
                            borderRadius: 4,
                            background: st.bg,
                            color: st.color,
                            border: `1px solid ${st.border}`,
                          }}
                        >
                          {st.label}
                        </span>
                        <span style={{ ...SANS, fontSize: 12, fontWeight: 600, color: T.textPrimary, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {f.name}
                        </span>
                        <span style={{ ...MONO, fontSize: 10.5, color: T.textMuted }}>
                          {(f.size / 1024).toFixed(1)} KB
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => setUploadFiles((prev) => prev.filter((_, i) => i !== idx))}
                        style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.errorBase, background: "none", border: "none", cursor: "pointer" }}
                      >
                        ✕
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Optional Batch Defaults (saves typing across 100 funds) */}
          <div
            style={{
              background: "#fafbfc",
              border: `1px solid ${T.border}`,
              borderRadius: 8,
              padding: "14px 16px",
              marginBottom: 18,
            }}
          >
            <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", letterSpacing: "0.04em", marginBottom: 10 }}>
              Optional Batch Defaults (Fallback When Not Detected In Document)
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 12 }}>
              <div>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                  Default Sponsor / GP / Client Complex
                </label>
                <input
                  type="text"
                  value={defaultSponsor}
                  onChange={(e) => setDefaultSponsor(e.target.value)}
                  placeholder="Auto-detect from each document"
                  style={{ ...SANS, width: "100%", marginTop: 4, padding: "8px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5, boxSizing: "border-box", background: "#fff" }}
                />
              </div>
              <div>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                  Default Reporting Period End
                </label>
                <input
                  type="date"
                  value={defaultReportDate}
                  onChange={(e) => setDefaultReportDate(e.target.value)}
                  style={{ ...MONO, width: "100%", marginTop: 4, padding: "7px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5, boxSizing: "border-box", background: "#fff" }}
                />
              </div>
              <div>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                  Default Torrance Mode
                </label>
                <select
                  value={defaultPubMode}
                  onChange={(e) => setDefaultPubMode(e.target.value as any)}
                  style={{ ...SANS, width: "100%", marginTop: 4, padding: "8px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5, boxSizing: "border-box", background: "#fff" }}
                >
                  <option value="">Auto-Recommend per Fund</option>
                  <option value="FULL">Full Torrance Platform</option>
                  <option value="SIDEWINDER_STANDALONE">Sidewinder Standalone (Excel/Doc Direct)</option>
                </select>
              </div>
            </div>
          </div>

          {/* Step 2 Footer */}
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
            <button
              type="button"
              onClick={() => setStep(1)}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 600,
                padding: "8px 14px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                background: "#fff",
                color: T.textPrimary,
                cursor: "pointer",
              }}
            >
              ← Back to Source Selection
            </button>

            <button
              type="button"
              disabled={scanningBatch || uploadFiles.length === 0}
              onClick={handleScanBulkBatch}
              className="glow-btn"
              style={{
                ...SANS,
                fontSize: 13,
                fontWeight: 700,
                padding: "10px 22px",
                borderRadius: 7,
                border: "none",
                background: scanningBatch || uploadFiles.length === 0 ? T.textMuted : T.actionBase,
                color: "#fff",
                cursor: scanningBatch || uploadFiles.length === 0 ? "not-allowed" : "pointer",
              }}
            >
              {scanningBatch
                ? `Scanning & Auto-Detecting ${uploadFiles.length} Files...`
                : `Scan & Auto-Detect Fund Types (${uploadFiles.length} ${uploadFiles.length === 1 ? "File" : "Files"}) →`}
            </button>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 3 SHARED BAR: CLIENT / FUND GROUP SEGREGATION & STP TEMPLATE */}
      {/* ================================================================= */}
      {step === 3 && ((source === "sec" && secInspectResult) || source === "upload") && (
        <div
          className="fade-in"
          style={{
            background: "#eef2ff",
            border: "1px solid #c7d2fe",
            borderRadius: 10,
            padding: "14px 18px",
            marginBottom: 14,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
            <div>
              <div style={{ ...SANS, fontSize: 12.5, fontWeight: 700, color: "#1e1b4b" }}>
                🔒 Client / Fund Group Data Segregation &amp; Multi-Tier STP Template
              </div>
              <div style={{ ...SANS, fontSize: 11.5, color: "#4338ca", marginTop: 2 }}>
                Every fund onboarded in this batch is isolated to the selected Client Group and bound to its Multi-Tier Template (Global System → Client Group → Fund Override).
              </div>
            </div>
            <label style={{ ...SANS, fontSize: 11.5, fontWeight: 600, color: "#3730a3", display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={autoCreateGroupTemplate}
                onChange={(e) => setAutoCreateGroupTemplate(e.target.checked)}
              />
              Auto-seed Client Group Template from harvested scale &amp; brand style
            </label>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: selectedFundGroupId ? "1fr 1fr" : "1fr 1fr 1fr", gap: 10 }}>
            <div>
              <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#3730a3", display: "block", marginBottom: 3 }}>
                Target Segregated Client / Fund Group
              </label>
              <select
                value={selectedFundGroupId}
                onChange={(e) => {
                  setSelectedFundGroupId(e.target.value);
                  setSelectedTemplateId("");
                }}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: "1px solid #a5b4fc", background: "#fff", fontSize: 12 }}
              >
                <option value="">+ Auto-Create New Segregated Client Group</option>
                {fundGroups.map((g) => (
                  <option key={g.id} value={g.id}>
                    🔒 {g.client_name} · {g.group_name} ({g.fund_count} funds)
                  </option>
                ))}
              </select>
            </div>
            {!selectedFundGroupId && (
              <div>
                <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#3730a3", display: "block", marginBottom: 3 }}>
                  New Client Group Name (optional)
                </label>
                <input
                  value={newFundGroupName}
                  onChange={(e) => setNewFundGroupName(e.target.value)}
                  placeholder={
                    source === "sec" && secInspectResult
                      ? `${secInspectResult.entity_name} Trust`
                      : `${defaultSponsor || "Sponsor"} Complex`
                  }
                  style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: "1px solid #a5b4fc", background: "#fff", fontSize: 12, boxSizing: "border-box" }}
                />
              </div>
            )}
            <div>
              <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#3730a3", display: "block", marginBottom: 3 }}>
                Multi-Tier Reporting Template
              </label>
              <select
                value={selectedTemplateId}
                onChange={(e) => setSelectedTemplateId(e.target.value)}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: "1px solid #a5b4fc", background: "#fff", fontSize: 12 }}
              >
                <option value="">
                  {selectedFundGroupId
                    ? "Use Client Group Default Template (Recommended)"
                    : "Auto-Create Client Group Template from Filing/Docs (Recommended)"}
                </option>
                {availableTemplates.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    [{tpl.scope_level}] {tpl.name} (v{tpl.version})
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 3A: SEC EDGAR FUND & TSR CONFIRMATION                        */}
      {/* ================================================================= */}
      {step === 3 && source === "sec" && secInspectResult && (
        <div
          className="fade-in"
          style={{
            background: T.cardBg,
            border: `1px solid ${T.border}`,
            borderRadius: 10,
            padding: 22,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 12, marginBottom: 16 }}>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <span style={{ ...MONO, fontSize: 10, fontWeight: 700, padding: "2px 8px", borderRadius: 4, background: T.actionBg, color: T.actionBase, border: "1px solid #bfdbfe" }}>
                  AUTO-DETECTED · FORM {secInspectResult.registration_form}
                </span>
                <span style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.textPrimary }}>
                  {secInspectResult.entity_name} — {secInspectResult.filing_purpose}
                </span>
              </div>
              <div style={{ ...MONO, fontSize: 11, color: T.textMuted, marginTop: 4 }}>
                Accession {secInspectResult.accession_number} ·{" "}
                {(secInspectResult.raw_size_bytes / (1024 * 1024)).toFixed(2)} MB ·{" "}
                <strong>{secInspectResult.funds.length}</strong>{" "}
                {secInspectResult.funds.length === 1 ? "fund" : "funds"} detected
                {secInspectResult.total_tsr_classes > 0
                  ? ` · ${secInspectResult.total_tsr_classes} share-class TSRs detected`
                  : ""}
              </div>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                onClick={() => setSelectedSecIndices(secInspectResult.funds.map((f) => f.index))}
                style={{ ...SANS, fontSize: 11, fontWeight: 600, padding: "5px 10px", borderRadius: 5, border: `1px solid ${T.border}`, background: "#fff", cursor: "pointer" }}
              >
                Select All ({secInspectResult.funds.length})
              </button>
              <button
                type="button"
                onClick={() => setSelectedSecIndices([])}
                style={{ ...SANS, fontSize: 11, fontWeight: 600, padding: "5px 10px", borderRadius: 5, border: `1px solid ${T.border}`, background: "#fff", color: T.textMuted, cursor: "pointer" }}
              >
                Clear All
              </button>
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 16 }}>
            {secInspectResult.funds.map((fundItem) => {
              const isSelected = selectedSecIndices.includes(fundItem.index);
              return (
                <div
                  key={fundItem.index}
                  style={{
                    background: isSelected ? "#fff" : "#f1f5f9",
                    border: `1px solid ${isSelected ? T.actionBase : T.border}`,
                    borderRadius: 8,
                    padding: "12px 14px",
                    opacity: isSelected ? 1 : 0.6,
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    gap: 12,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "flex-start", gap: 10, flex: 1 }}>
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleSecFundIndex(fundItem.index)}
                      style={{ marginTop: 3, cursor: "pointer", width: 15, height: 15 }}
                    />
                    <div style={{ flex: 1 }}>
                      <div style={{ ...SANS, fontSize: 13, fontWeight: 700, color: T.textPrimary }}>
                        {fundItem.fund_name}
                      </div>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 5 }}>
                        {fundItem.detected_statements.map((st) => (
                          <span
                            key={st}
                            style={{ ...MONO, fontSize: 9.5, fontWeight: 700, padding: "2px 6px", borderRadius: 4, background: T.okBg, color: T.okBase, border: `1px solid ${T.okBorder}` }}
                          >
                            {st === "FINANCIAL_HIGHLIGHTS" ? "FIN. HIGHLIGHTS" : st}
                          </span>
                        ))}
                        {fundItem.has_notes && (
                          <span style={{ ...MONO, fontSize: 9.5, fontWeight: 700, padding: "2px 6px", borderRadius: 4, background: "#fef3c7", color: "#92400e", border: "1px solid #fcd34d" }}>
                            NOTES + MONIKERS
                          </span>
                        )}
                      </div>
                      {fundItem.share_classes.length > 0 && (
                        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 5, marginTop: 7 }}>
                          <span style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: T.textMuted }}>
                            TSR Classes ({fundItem.share_classes.length}):
                          </span>
                          {fundItem.share_classes.map((sc, ci) => (
                            <span
                              key={ci}
                              style={{ ...MONO, fontSize: 9.5, fontWeight: 600, padding: "2px 7px", borderRadius: 4, background: T.aiBg, color: T.aiBase, border: `1px solid ${T.aiBorder}` }}
                            >
                              {sc.class_name}
                              {sc.ticker ? ` · ${sc.ticker}` : ""}
                              {sc.expense_ratio ? ` (${sc.expense_ratio})` : ""}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => toggleSecFundIndex(fundItem.index)}
                    style={{ ...SANS, fontSize: 11, fontWeight: 600, padding: "4px 10px", borderRadius: 5, border: `1px solid ${T.border}`, background: "#fff", color: isSelected ? T.errorBase : T.actionBase, cursor: "pointer" }}
                  >
                    {isSelected ? "Exclude" : "Include"}
                  </button>
                </div>
              );
            })}
          </div>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12, paddingTop: 14, borderTop: `1px solid ${T.border}` }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
              <button
                type="button"
                onClick={() => setStep(2)}
                style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "8px 14px", borderRadius: 6, border: `1px solid ${T.border}`, background: "#fff", cursor: "pointer" }}
              >
                ← Back to Filings
              </button>
              <label style={{ display: "flex", alignItems: "center", gap: 7, ...SANS, fontSize: 12, fontWeight: 600, color: T.textPrimary, opacity: secInspectResult.will_build_tsr ? 1 : 0.6 }}>
                <input
                  type="checkbox"
                  checked={buildTsrPerClass && secInspectResult.will_build_tsr}
                  disabled={!secInspectResult.will_build_tsr}
                  onChange={(e) => setBuildTsrPerClass(e.target.checked)}
                />
                {secInspectResult.will_build_tsr
                  ? `Build per-class TSRs (${selectedSecTsrCount} TSRs)`
                  : "Per-class TSRs apply to Form N-1A N-CSR filings"}
              </label>
            </div>
            <button
              type="button"
              disabled={executingSecBatch || selectedSecIndices.length === 0}
              onClick={handleConfirmSecBatch}
              className="glow-btn"
              style={{
                ...SANS,
                fontSize: 13,
                fontWeight: 700,
                padding: "10px 22px",
                borderRadius: 7,
                border: "none",
                background: executingSecBatch || selectedSecIndices.length === 0 ? T.textMuted : T.actionBase,
                color: "#fff",
                cursor: executingSecBatch || selectedSecIndices.length === 0 ? "not-allowed" : "pointer",
              }}
            >
              {executingSecBatch
                ? `Onboarding ${selectedSecIndices.length} Funds...`
                : `Confirm & Onboard ${selectedSecIndices.length} ${selectedSecIndices.length === 1 ? "Fund" : "Funds"}${
                    buildTsrPerClass && selectedSecTsrCount > 0 ? ` (+ ${selectedSecTsrCount} TSRs)` : ""
                  } →`}
            </button>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 3B: BULK UPLOAD 100-FUND REVIEW, CONFIRM & OVERRIDE GRID     */}
      {/* ================================================================= */}
      {step === 3 && source === "upload" && (
        <BulkStagingGrid
          rows={bulkRows}
          warnings={bulkWarnings}
          totalFilesReceived={bulkTotalFiles}
          executing={startingBulkJob}
          onChangeRows={setBulkRows}
          onBackToUpload={() => setStep(2)}
          onConfirmExecute={handleExecuteBulkBatch}
        />
      )}

      {/* ================================================================= */}
      {/* STEP 4A: SEC BATCH COMPLETION RESULTS                             */}
      {/* ================================================================= */}
      {step === 4 && source === "sec" && secBatchSummary && (
        <div className="fade-in">
          <div style={{ background: T.okBg, border: `1px solid ${T.okBorder}`, borderRadius: 10, padding: "18px 22px", marginBottom: 18 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
              <div>
                <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.okBase }}>
                  ✓ Onboarded {secBatchSummary.total_funds_onboarded}{" "}
                  {secBatchSummary.total_funds_onboarded === 1 ? "Fund" : "Funds"} from{" "}
                  {secBatchSummary.entity_name} ({secBatchSummary.form_type})
                </div>
                <div style={{ ...SANS, fontSize: 12.5, color: T.textPrimary, marginTop: 4 }}>
                  {secBatchSummary.filing_purpose} · <strong>{secBatchSummary.total_statements}</strong> GAAP statements ·{" "}
                  <strong>{secBatchSummary.total_notes}</strong> Notes analyzed ·{" "}
                  <strong>{secBatchSummary.total_tsr_documents}</strong> Share-Class TSRs built
                </div>
                {(secBatchSummary.fund_group_name || secBatchSummary.template_name) && (
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
                    {secBatchSummary.fund_group_name && (
                      <span style={{ ...MONO, fontSize: 10.5, fontWeight: 700, padding: "2px 8px", borderRadius: 4, background: "#eef2ff", color: "#3730a3", border: "1px solid #c7d2fe" }}>
                        🔒 Group: {secBatchSummary.fund_group_name}
                      </span>
                    )}
                    {secBatchSummary.template_name && (
                      <span style={{ ...MONO, fontSize: 10.5, fontWeight: 700, padding: "2px 8px", borderRadius: 4, background: "#fff", color: T.actionBase, border: `1px solid ${T.border}` }}>
                        ⚙ Template: {secBatchSummary.template_name}
                      </span>
                    )}
                  </div>
                )}
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {onBackToDashboard && (
                  <button
                    onClick={onBackToDashboard}
                    style={{ ...SANS, fontSize: 12.5, fontWeight: 700, padding: "9px 16px", borderRadius: 7, border: `1px solid ${T.okBorder}`, background: "#fff", color: T.textPrimary, cursor: "pointer" }}
                  >
                    View on Fund Dashboard
                  </button>
                )}
                {secBatchSummary.funds[0] && (
                  <button
                    onClick={() =>
                      onOpenFundWorkspace
                        ? onOpenFundWorkspace(secBatchSummary.funds[0].fund_id, "statements")
                        : onOpenSidewinder(secBatchSummary.funds[0].document_id)
                    }
                    className="glow-btn"
                    style={{ ...SANS, fontSize: 12.5, fontWeight: 700, padding: "9px 16px", borderRadius: 7, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
                  >
                    Open Fund Workspace →
                  </button>
                )}
              </div>
            </div>
          </div>

          <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
              <thead>
                <tr style={{ background: T.appBg, borderBottom: `1px solid ${T.border}` }}>
                  {["Fund", "GAAP Statements", "Notes & Monikers", "Class TSRs (Rule 30e-1)", ""].map((h) => (
                    <th key={h} style={{ ...SANS, fontSize: 10, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", padding: "9px 14px", textAlign: "left" }}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {secBatchSummary.funds.map((f) => (
                  <tr key={f.fund_id} style={{ borderBottom: `1px solid ${T.border}` }}>
                    <td style={{ padding: "10px 14px" }}>
                      <div style={{ ...SANS, fontWeight: 700, color: T.textPrimary }}>{f.fund_name}</div>
                      <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>{f.fund_code} · {f.lifecycle_status}</div>
                    </td>
                    <td style={{ ...MONO, padding: "10px 14px", fontWeight: 600 }}>{f.statement_count}</td>
                    <td style={{ ...MONO, padding: "10px 14px" }}>{f.note_count} notes · {f.moniker_count} monikers</td>
                    <td style={{ padding: "10px 14px" }}>
                      {f.tsr_documents.length > 0 ? (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
                          {f.tsr_documents.map((t) => (
                            <button
                              key={t.document_id}
                              onClick={() =>
                                onOpenFundWorkspace
                                  ? onOpenFundWorkspace(f.fund_id, "publishing", t.document_id)
                                  : onOpenSidewinder(t.document_id)
                              }
                              style={{ ...MONO, fontSize: 10, fontWeight: 700, padding: "3px 7px", borderRadius: 4, background: T.aiBg, color: T.aiBase, border: `1px solid ${T.aiBorder}`, cursor: "pointer" }}
                            >
                              {t.class_name}{t.ticker ? ` (${t.ticker})` : ""} ↗
                            </button>
                          ))}
                        </div>
                      ) : (
                        <span style={{ color: T.textMuted }}>—</span>
                      )}
                    </td>
                    <td style={{ padding: "10px 14px", textAlign: "right", whiteSpace: "nowrap" }}>
                      <div style={{ display: "inline-flex", gap: 6 }}>
                        {onOpenFundWorkspace && (
                          <button
                            onClick={() => onOpenFundWorkspace(f.fund_id, "statements")}
                            style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "6px 10px", borderRadius: 5, border: `1px solid ${T.border}`, background: "#fff", cursor: "pointer" }}
                          >
                            Statements
                          </button>
                        )}
                        <button
                          onClick={() =>
                            onOpenFundWorkspace
                              ? onOpenFundWorkspace(f.fund_id, "publishing", f.document_id)
                              : onOpenSidewinder(f.document_id)
                          }
                          style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "6px 10px", borderRadius: 5, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
                        >
                          Publish →
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* STEP 4B: LIVE ASYNC BULK BATCH PROGRESS & RESULTS DASHBOARD       */}
      {/* ================================================================= */}
      {step === 4 && source === "upload" && bulkJob && (
        <div className="fade-in">
          {/* Progress Header Card */}
          <div
            style={{
              background:
                bulkJob.status === "COMPLETED"
                  ? T.okBg
                  : bulkJob.status === "FAILED"
                    ? T.errorBg
                    : T.cardBg,
              border: `1px solid ${
                bulkJob.status === "COMPLETED"
                  ? T.okBorder
                  : bulkJob.status === "FAILED"
                    ? T.errorBorder
                    : T.border
              }`,
              borderRadius: 10,
              padding: "18px 22px",
              marginBottom: 18,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 14, marginBottom: 14 }}>
              <div>
                <div
                  style={{
                    ...SANS,
                    fontSize: 16,
                    fontWeight: 700,
                    color:
                      bulkJob.status === "COMPLETED"
                        ? T.okBase
                        : bulkJob.status === "FAILED"
                          ? T.errorBase
                          : T.textPrimary,
                  }}
                >
                  {bulkJob.status === "RUNNING"
                    ? `Onboarding ${bulkJob.total_funds} Funds in Parallel...`
                    : bulkJob.status === "COMPLETED"
                      ? `✓ Successfully Onboarded ${bulkJob.completed_funds} ${bulkJob.completed_funds === 1 ? "Fund" : "Funds"}`
                      : bulkJob.status === "COMPLETED_WITH_ERRORS"
                        ? `Onboarded ${bulkJob.completed_funds} of ${bulkJob.total_funds} Funds (${bulkJob.failed_funds} Failed)`
                        : `Batch Onboarding Failed (${bulkJob.failed_funds} Errors)`}
                </div>
                <div style={{ ...SANS, fontSize: 12.5, color: T.textPrimary, marginTop: 4 }}>
                  Job <code style={{ ...MONO, fontSize: 11 }}>{bulkJob.job_id}</code> ·{" "}
                  <strong>{bulkJob.completed_funds}</strong> completed ·{" "}
                  <strong>{bulkJob.failed_funds}</strong> failed ·{" "}
                  <strong>{bulkJob.total_statements}</strong> statements ·{" "}
                  <strong>{bulkJob.total_notes}</strong> notes compiled to Sidewinder
                </div>
              </div>

              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {bulkJob.failed_funds > 0 && bulkJob.status !== "RUNNING" && (
                  <button
                    type="button"
                    onClick={handleRetryFailedBulk}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "8px 14px",
                      borderRadius: 7,
                      border: `1px solid ${T.errorBorder}`,
                      background: "#fff",
                      color: T.errorBase,
                      cursor: "pointer",
                    }}
                  >
                    ↻ Retry {bulkJob.failed_funds} Failed
                  </button>
                )}
                {onBackToDashboard && bulkJob.status !== "RUNNING" && (
                  <button
                    type="button"
                    onClick={onBackToDashboard}
                    style={{
                      ...SANS,
                      fontSize: 12.5,
                      fontWeight: 700,
                      padding: "8px 16px",
                      borderRadius: 7,
                      border: `1px solid ${T.border}`,
                      background: "#fff",
                      color: T.textPrimary,
                      cursor: "pointer",
                    }}
                  >
                    View on Fund Dashboard
                  </button>
                )}
                {firstCompletedBulk?.result && bulkJob.status !== "RUNNING" && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenFundWorkspace
                        ? onOpenFundWorkspace(firstCompletedBulk.result!.fund_id, "statements")
                        : onOpenSidewinder(firstCompletedBulk.result!.document_id)
                    }
                    className="glow-btn"
                    style={{
                      ...SANS,
                      fontSize: 12.5,
                      fontWeight: 700,
                      padding: "8px 16px",
                      borderRadius: 7,
                      border: "none",
                      background: T.actionBase,
                      color: "#fff",
                      cursor: "pointer",
                    }}
                  >
                    Open First Fund Workspace →
                  </button>
                )}
              </div>
            </div>

            {/* Progress Bar */}
            <div style={{ width: "100%", height: 10, background: "rgba(15, 23, 42, 0.08)", borderRadius: 99, overflow: "hidden" }}>
              <div
                style={{
                  width: `${jobProgressPct}%`,
                  height: "100%",
                  background:
                    bulkJob.failed_funds > 0 && bulkJob.completed_funds === 0
                      ? T.errorBase
                      : bulkJob.status === "COMPLETED"
                        ? T.okBase
                        : T.actionBase,
                  transition: "width 0.3s ease",
                }}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", marginTop: 6, ...MONO, fontSize: 11, color: T.textMuted }}>
              <span>
                {bulkJob.completed_funds + bulkJob.failed_funds} / {bulkJob.total_funds} processed
              </span>
              <span>{jobProgressPct}%</span>
            </div>
          </div>

          {/* Per-Fund Results Table */}
          <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
            <div style={{ padding: "10px 16px", background: "#fafbfc", borderBottom: `1px solid ${T.border}`, display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(
                [
                  { id: "ALL", label: `All (${bulkJob.items.length})` },
                  { id: "COMPLETED", label: `Completed (${bulkJob.completed_funds})` },
                  {
                    id: "ACTIVE",
                    label: `Queued / Running (${bulkJob.total_funds - bulkJob.completed_funds - bulkJob.failed_funds})`,
                  },
                  { id: "FAILED", label: `Failed (${bulkJob.failed_funds})` },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setJobFilter(t.id)}
                  style={{
                    ...SANS,
                    fontSize: 11.5,
                    fontWeight: 700,
                    padding: "4px 10px",
                    borderRadius: 5,
                    border: `1px solid ${jobFilter === t.id ? T.actionBase : T.border}`,
                    background: jobFilter === t.id ? T.actionBase : "#fff",
                    color: jobFilter === t.id ? "#fff" : T.textPrimary,
                    cursor: "pointer",
                  }}
                >
                  {t.label}
                </button>
              ))}
            </div>

            <div style={{ maxHeight: 460, overflowY: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                <thead>
                  <tr style={{ position: "sticky", top: 0, background: T.appBg, borderBottom: `1px solid ${T.border}` }}>
                    {["Fund", "Regime & Vehicle Type", "Status", "Extracted Output", ""].map((h) => (
                      <th key={h} style={{ ...SANS, fontSize: 10, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", padding: "9px 14px", textAlign: "left" }}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredJobItems.map((it) => {
                    const pill =
                      it.status === "COMPLETED"
                        ? { label: "✓ COMPLETED", bg: T.okBg, color: T.okBase, border: T.okBorder }
                        : it.status === "FAILED"
                          ? { label: "✕ FAILED", bg: T.errorBg, color: T.errorBase, border: T.errorBorder }
                          : it.status === "PROCESSING"
                            ? { label: "⟳ PROCESSING", bg: T.actionBg, color: T.actionBase, border: "#bfdbfe" }
                            : { label: "• QUEUED", bg: T.appBg, color: T.textMuted, border: T.border };
                    return (
                      <tr key={it.item_id} style={{ borderBottom: `1px solid ${T.border}` }}>
                        <td style={{ padding: "10px 14px" }}>
                          <div style={{ ...SANS, fontWeight: 700, color: T.textPrimary }}>{it.fund_name}</div>
                          {it.result && (
                            <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                              {it.result.fund_code} · {it.result.period_label}
                            </div>
                          )}
                        </td>
                        <td style={{ padding: "10px 14px" }}>
                          <div style={{ ...SANS, fontSize: 12, fontWeight: 600, color: T.textPrimary }}>
                            {it.fund_structure}
                          </div>
                          <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                            {it.regulatory_regime}
                          </div>
                        </td>
                        <td style={{ padding: "10px 14px" }}>
                          <span
                            style={{
                              ...MONO,
                              fontSize: 10,
                              fontWeight: 700,
                              padding: "2px 7px",
                              borderRadius: 4,
                              background: pill.bg,
                              color: pill.color,
                              border: `1px solid ${pill.border}`,
                              whiteSpace: "nowrap",
                            }}
                          >
                            {pill.label}
                          </span>
                          {it.error && (
                            <div style={{ ...SANS, fontSize: 11, color: T.errorBase, marginTop: 4 }}>
                              {it.error}
                            </div>
                          )}
                        </td>
                        <td style={{ padding: "10px 14px" }}>
                          {it.result ? (
                            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                {it.result.stp_executed && (
                                  <span style={{ ...MONO, fontSize: 9.5, fontWeight: 700, padding: "2px 6px", borderRadius: 4, background: "#eef2ff", color: "#3730a3", border: "1px solid #c7d2fe" }}>
                                    ⚡ LIVE STP · {it.result.tb_rows_ingested || 0} GL · {it.result.holdings_ingested || 0} Pos · {it.result.cross_checks_passed || 0}/{it.result.cross_checks_total || 0} PASS
                                  </span>
                                )}
                                <span style={{ ...MONO, fontSize: 11, color: T.textPrimary }}>
                                  {it.result.statement_count} stmts · {it.result.note_count} notes ·{" "}
                                  {it.result.moniker_count} monikers
                                </span>
                                {(it.result.source_formats || []).map((fmt) => {
                                  const st = getFormatBadgeStyle(fmt);
                                  return (
                                    <span
                                      key={fmt}
                                      style={{
                                        ...MONO,
                                        fontSize: 9,
                                        fontWeight: 700,
                                        padding: "1px 5px",
                                        borderRadius: 3,
                                        background: st.bg,
                                        color: st.color,
                                        border: `1px solid ${st.border}`,
                                      }}
                                    >
                                      {st.label}
                                    </span>
                                  );
                                })}
                              </div>
                              {(it.result.fund_group_name || it.result.template_name) && (
                                <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                                  {it.result.fund_group_name ? `🔒 ${it.result.fund_group_name}` : ""}
                                  {it.result.fund_group_name && it.result.template_name ? " · " : ""}
                                  {it.result.template_name ? `⚙ ${it.result.template_name}` : ""}
                                </div>
                              )}
                            </div>
                          ) : (
                            <span style={{ ...SANS, fontSize: 11, color: T.textMuted }}>—</span>
                          )}
                        </td>
                        <td style={{ padding: "10px 14px", textAlign: "right", whiteSpace: "nowrap" }}>
                          {it.result && (
                            <div style={{ display: "inline-flex", gap: 6 }}>
                              {onOpenFundWorkspace && it.result.stp_executed && (
                                <button
                                  type="button"
                                  onClick={() => onOpenFundWorkspace(it.result!.fund_id, "explorer")}
                                  style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "5px 10px", borderRadius: 5, border: `1px solid ${T.aiBorder}`, background: T.aiBg, color: T.aiBase, cursor: "pointer" }}
                                >
                                  Data Explorer
                                </button>
                              )}
                              {onOpenFundWorkspace && (
                                <button
                                  type="button"
                                  onClick={() => onOpenFundWorkspace(it.result!.fund_id, "statements")}
                                  style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "5px 10px", borderRadius: 5, border: `1px solid ${T.border}`, background: "#fff", cursor: "pointer" }}
                                >
                                  Statements
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() =>
                                  onOpenFundWorkspace
                                    ? onOpenFundWorkspace(it.result!.fund_id, "publishing", it.result!.document_id)
                                    : onOpenSidewinder(it.result!.document_id)
                                }
                                style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "5px 10px", borderRadius: 5, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
                              >
                                Sidewinder →
                              </button>
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
