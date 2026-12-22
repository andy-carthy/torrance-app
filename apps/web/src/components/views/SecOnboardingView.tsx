import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { T, MONO, SANS } from "../../theme/tokens";
import { apiClient, getStoredAccessToken } from "../../lib/api";

type FilingCategory = "N_CSR" | "PROSPECTUS";
type RegulatoryRegime =
  | "EXEMPT_PRIVATE"
  | "NON_US_OFFSHORE"
  | "NON_SEC_INSTITUTIONAL"
  | "SEC_REGISTERED";
type DocumentPurpose =
  | "ANNUAL_FINANCIALS"
  | "INTERIM_FINANCIALS"
  | "QUARTERLY_REPORT"
  | "OFFERING_DOC"
  | "EXCEL_STATEMENTS";

const REGIME_OPTIONS: {
  value: RegulatoryRegime;
  label: string;
  sublabel: string;
  defaultStructure: string;
}[] = [
  {
    value: "EXEMPT_PRIVATE",
    label: "Exempt / Private Fund",
    sublabel: "Reg D · 3(c)(1) / 3(c)(7) · Non-SEC",
    defaultStructure: "Private Equity",
  },
  {
    value: "NON_US_OFFSHORE",
    label: "Non-U.S. / Offshore",
    sublabel: "Cayman · UCITS · AIFMD · SICAV",
    defaultStructure: "Offshore / Cayman Fund",
  },
  {
    value: "NON_SEC_INSTITUTIONAL",
    label: "Non-SEC Institutional",
    sublabel: "CIT · CPO/CTA · SMA · Pension",
    defaultStructure: "Collective Investment Trust (CIT)",
  },
  {
    value: "SEC_REGISTERED",
    label: "SEC Registered (1940 Act)",
    sublabel: "OEF · ETF · CEF · Interval · BDC · UIT",
    defaultStructure: "Open-End Mutual Fund (OEF)",
  },
];

const FUND_STRUCTURE_GROUPS: { group: string; options: string[] }[] = [
  {
    group: "Exempt / Private Funds (Non-SEC)",
    options: [
      "Private Equity",
      "Hedge Fund",
      "Private Credit",
      "Real Estate / Infrastructure",
      "Venture Capital",
      "Fund of Funds",
    ],
  },
  {
    group: "Non-U.S. / Offshore Vehicles",
    options: [
      "Offshore / Cayman Fund",
      "UCITS / AIFMD",
      "Luxembourg SICAV",
    ],
  },
  {
    group: "Non-SEC Institutional Vehicles",
    options: [
      "Collective Investment Trust (CIT)",
      "Commodity Pool (CPO / CTA)",
      "Separately Managed Account (SMA)",
      "Pension / Endowment",
    ],
  },
  {
    group: "SEC Registered (1940 Act)",
    options: [
      "Open-End Mutual Fund (OEF)",
      "Exchange-Traded Fund (ETF)",
      "Closed-End Fund (CEF)",
      "Interval / Tender Offer Fund",
      "Business Development Company (BDC)",
      "Money Market Fund (2a-7)",
      "Unit Investment Trust (UIT)",
    ],
  },
];

const DOCUMENT_PURPOSE_OPTIONS: { value: DocumentPurpose; label: string }[] = [
  { value: "ANNUAL_FINANCIALS", label: "Annual Financial Statements (Audited / Unaudited)" },
  { value: "INTERIM_FINANCIALS", label: "Semi-Annual / Interim Financial Statements" },
  { value: "QUARTERLY_REPORT", label: "Quarterly Investor / Partner Report" },
  { value: "OFFERING_DOC", label: "Offering Memorandum / PPM / Prospectus" },
  { value: "EXCEL_STATEMENTS", label: "Financial Statements Workbook (Excel Direct)" },
];

const ACCOUNTING_STANDARD_OPTIONS = [
  "US GAAP (ASC 946)",
  "IFRS",
  "Tax Basis",
  "Statutory / Local GAAP",
];

const BASE_CURRENCY_OPTIONS = ["USD", "EUR", "GBP", "CAD", "CHF", "JPY"];

function getFileFormatBadge(filename: string): {
  label: string;
  bg: string;
  color: string;
  border: string;
} {
  const lower = filename.toLowerCase();
  if (lower.endsWith(".xlsx") || lower.endsWith(".xlsm")) {
    return { label: "EXCEL", bg: "#ecfdf5", color: "#047857", border: "#a7f3d0" };
  }
  if (lower.endsWith(".docx")) {
    return { label: "WORD", bg: "#eff6ff", color: "#1d4ed8", border: "#bfdbfe" };
  }
  return { label: "PDF", bg: "#fef2f2", color: "#b91c1c", border: "#fecaca" };
}

interface TsrDocumentRef {
  document_id: string;
  class_name: string;
  ticker?: string | null;
  title: string;
}

interface OnboardingResult {
  fund_id: string;
  fund_code: string;
  fund_name: string;
  lifecycle_status: string;
  period_id: string;
  period_label: string;
  sec_filing_id?: string | null;
  form_type: string;
  filing_category?: FilingCategory | null;
  regulatory_regime?: string | null;
  fund_structure?: string | null;
  source_formats?: string[];
  document_id: string;
  style_library_id: string;
  statement_count: number;
  note_count: number;
  moniker_count: number;
  tsr_documents: TsrDocumentRef[];
  steps_completed: string[];
}

interface BatchOnboardingResult {
  cik: string;
  entity_name: string;
  accession_number: string;
  form_type: string;
  filing_category: FilingCategory;
  registration_form: string;
  filing_purpose: string;
  is_n1a_filer: boolean;
  total_funds_onboarded: number;
  total_statements: number;
  total_notes: number;
  total_tsr_documents: number;
  funds: OnboardingResult[];
}

interface DiscoveredShareClass {
  class_name: string;
  ticker?: string | null;
  cost_per_10k?: string | null;
  expense_ratio?: string | null;
}

interface DiscoveredFund {
  index: number;
  fund_name: string;
  detected_statements: string[];
  has_notes: boolean;
  is_combined_trust: boolean;
  share_classes: DiscoveredShareClass[];
}

interface InspectResult {
  cik: string;
  entity_name: string;
  accession_number: string;
  form_type: string;
  filing_category: FilingCategory;
  registration_form: string;
  filing_purpose: string;
  is_n1a_filer: boolean;
  will_build_tsr: boolean;
  total_tsr_classes: number;
  raw_size_bytes: number;
  funds: DiscoveredFund[];
}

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
  const [mode, setMode] = useState<"sec" | "upload">("sec");
  const [cikInput, setCikInput] = useState("0000842790");
  const [categoryFilter, setCategoryFilter] = useState<"ALL" | FilingCategory>("ALL");
  const [lookupResult, setLookupResult] = useState<any | null>(null);
  const [lookupLoading, setLookupLoading] = useState(false);
  const [lookupError, setLookupError] = useState<string | null>(null);

  // Confirmation step state
  const [inspectingKey, setInspectingKey] = useState<string | null>(null);
  const [inspectResult, setInspectResult] = useState<InspectResult | null>(null);
  const [selectedFundIndices, setSelectedFundIndices] = useState<number[]>([]);
  const [buildTsrPerClass, setBuildTsrPerClass] = useState(true);

  const [confirmingBatch, setConfirmingBatch] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [batchSummary, setBatchSummary] = useState<BatchOnboardingResult | null>(null);
  const [singleSummary, setSingleSummary] = useState<OnboardingResult | null>(null);

  // Multi-format Document Upload state (Non-SEC, Exempt, Offshore, Institutional, Registered)
  const [docRegime, setDocRegime] = useState<RegulatoryRegime>("EXEMPT_PRIVATE");
  const [docStructure, setDocStructure] = useState("Private Equity");
  const [docPurpose, setDocPurpose] = useState<DocumentPurpose>("ANNUAL_FINANCIALS");
  const [docFundName, setDocFundName] = useState("");
  const [docSponsorName, setDocSponsorName] = useState("");
  const [docFundCode, setDocFundCode] = useState("");
  const [docReportDate, setDocReportDate] = useState("2025-12-31");
  const [docAccounting, setDocAccounting] = useState("US GAAP (ASC 946)");
  const [docCurrency, setDocCurrency] = useState("USD");
  const [docPublishingMode, setDocPublishingMode] = useState<"FULL" | "SIDEWINDER_STANDALONE">("FULL");
  const [docFiles, setDocFiles] = useState<File[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);

  const { data: samples = [] } = useQuery({
    queryKey: ["sec-samples"],
    queryFn: async () => {
      const { data } = await apiClient.GET("/api/v1/onboarding/sec/samples");
      return data ?? [];
    },
  });

  const handleLookup = async (overrideCik?: string) => {
    const targetCik = (overrideCik ?? cikInput).trim();
    if (!targetCik) return;
    setCikInput(targetCik);
    setLookupLoading(true);
    setLookupError(null);
    setImportError(null);
    setInspectResult(null);
    setSelectedFundIndices([]);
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
        setLookupError(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "SEC lookup failed. Sign in with a real API account and verify the CIK."
        );
        setLookupResult(null);
      } else {
        setLookupResult(data);
      }
    } catch (err: any) {
      setLookupError(err?.message || "Unable to reach Torrance API.");
    } finally {
      setLookupLoading(false);
    }
  };

  const handleAnalyzeFiling = async (
    cik: string,
    filingCategory: FilingCategory,
    accessionNumber?: string
  ) => {
    const busyKey = accessionNumber || filingCategory;
    setInspectingKey(busyKey);
    setImportError(null);
    setBatchSummary(null);
    setSingleSummary(null);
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
        setImportError(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "Failed to analyze SEC filing structure."
        );
      } else {
        const res = data as InspectResult;
        setInspectResult(res);
        // Default to ALL discovered funds selected so user can confirm all or remove individual funds
        setSelectedFundIndices(res.funds.map((f) => f.index));
        setBuildTsrPerClass(res.will_build_tsr);
      }
    } catch (err: any) {
      setImportError(err?.message || "Unexpected error analyzing SEC filing.");
    } finally {
      setInspectingKey(null);
    }
  };

  const toggleFundIndex = (idx: number) => {
    setSelectedFundIndices((prev) =>
      prev.includes(idx) ? prev.filter((i) => i !== idx) : [...prev, idx].sort((a, b) => a - b)
    );
  };

  const handleConfirmBatchImport = async () => {
    if (!inspectResult || selectedFundIndices.length === 0) return;
    setConfirmingBatch(true);
    setImportError(null);
    setBatchSummary(null);
    setSingleSummary(null);
    try {
      const { data, error } = await apiClient.POST("/api/v1/onboarding/sec/import-batch", {
        body: {
          cik: inspectResult.cik,
          filing_category: inspectResult.filing_category,
          accession_number: inspectResult.accession_number,
          fund_indices: selectedFundIndices,
          build_tsr_per_class: buildTsrPerClass,
        },
      });
      if (error || !data) {
        setImportError(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "Failed to onboard selected funds."
        );
      } else {
        setBatchSummary(data as BatchOnboardingResult);
        setInspectResult(null);
        await qc.invalidateQueries({ queryKey: ["funds"] });
        await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setImportError(err?.message || "Unexpected error during batch onboarding.");
    } finally {
      setConfirmingBatch(false);
    }
  };

  const appendSelectedFiles = (incoming: FileList | File[]) => {
    const allowedExt = [".pdf", ".docx", ".xlsx", ".xlsm"];
    const valid: File[] = [];
    const rejected: string[] = [];
    Array.from(incoming).forEach((f) => {
      const lower = f.name.toLowerCase();
      if (allowedExt.some((ext) => lower.endsWith(ext))) {
        valid.push(f);
      } else {
        rejected.push(f.name);
      }
    });
    if (rejected.length > 0) {
      setImportError(
        `Unsupported file(s): ${rejected.join(", ")}. Please upload PDF (.pdf), Word (.docx), or Excel (.xlsx, .xlsm) files.`
      );
    } else {
      setImportError(null);
    }
    if (valid.length > 0) {
      setDocFiles((prev) => {
        const existingKeys = new Set(prev.map((p) => `${p.name}:${p.size}`));
        const merged = [...prev];
        valid.forEach((f) => {
          const key = `${f.name}:${f.size}`;
          if (!existingKeys.has(key)) {
            merged.push(f);
            existingKeys.add(key);
          }
        });
        return merged;
      });
    }
  };

  const removeSelectedFile = (index: number) => {
    setDocFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const handleRegimeSelect = (nextRegime: RegulatoryRegime) => {
    setDocRegime(nextRegime);
    const meta = REGIME_OPTIONS.find((r) => r.value === nextRegime);
    if (meta) {
      setDocStructure(meta.defaultStructure);
    }
    if (nextRegime === "NON_US_OFFSHORE") {
      setDocAccounting("IFRS");
    } else if (docAccounting === "IFRS") {
      setDocAccounting("US GAAP (ASC 946)");
    }
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (docFiles.length === 0 || !docFundName.trim()) return;
    setUploading(true);
    setImportError(null);
    setBatchSummary(null);
    setSingleSummary(null);
    try {
      const fd = new FormData();
      fd.append("fund_name", docFundName.trim());
      if (docSponsorName.trim()) fd.append("client_name", docSponsorName.trim());
      if (docFundCode.trim()) fd.append("fund_code", docFundCode.trim());
      fd.append("regulatory_regime", docRegime);
      fd.append("fund_structure", docStructure);
      fd.append("document_purpose", docPurpose);
      fd.append("accounting_standard", docAccounting);
      fd.append("base_currency", docCurrency);
      fd.append("publishing_mode", docPublishingMode);
      if (docReportDate) fd.append("report_date", docReportDate);
      docFiles.forEach((f) => fd.append("files", f));

      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/documents/import`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: fd,
      });
      const json = await resp.json();
      if (!resp.ok) {
        setImportError(
          typeof json?.detail === "string"
            ? json.detail
            : "Document onboarding failed. Please verify the files and fields."
        );
      } else {
        setSingleSummary(json as OnboardingResult);
        setDocFiles([]);
        await qc.invalidateQueries({ queryKey: ["funds"] });
        await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    } catch (err: any) {
      setImportError(err?.message || "Failed to upload fund documents.");
    } finally {
      setUploading(false);
    }
  };

  const selectedTsrCount = inspectResult
    ? inspectResult.funds
        .filter((f) => selectedFundIndices.includes(f.index))
        .reduce((acc, f) => acc + f.share_classes.length, 0)
    : 0;

  return (
    <div style={{ padding: "24px 32px", maxWidth: 1220, margin: "0 auto" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          marginBottom: 20,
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
          <div style={{ ...SANS, fontSize: 20, fontWeight: 700, color: T.textPrimary }}>
            Automated Fund Onboarding
          </div>
          <div style={{ ...SANS, fontSize: 13, color: T.textMuted, marginTop: 3 }}>
            {mode === "sec"
              ? "Pull SEC N-CSR or Prospectus filings live from EDGAR, confirm which funds to onboard, extract Notes & monikers, and build per-class TSRs for N-1A filers."
              : "Onboard Exempt Private, Offshore, Non-SEC Institutional, or 1940 Act Registered funds from PDF, Word (.docx), and/or Excel (.xlsx/.xlsm) files."}
          </div>
        </div>

        <div
          style={{
            display: "flex",
            background: T.cardBg,
            border: `1px solid ${T.border}`,
            borderRadius: 7,
            padding: 3,
            gap: 2,
          }}
        >
          <button
            onClick={() => {
              setMode("sec");
              setImportError(null);
            }}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 600,
              padding: "6px 14px",
              borderRadius: 5,
              border: "none",
              background: mode === "sec" ? T.actionBase : "transparent",
              color: mode === "sec" ? "#fff" : T.textMuted,
              cursor: "pointer",
            }}
          >
            SEC EDGAR Live Pull
          </button>
          <button
            onClick={() => {
              setMode("upload");
              setImportError(null);
            }}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 600,
              padding: "6px 14px",
              borderRadius: 5,
              border: "none",
              background: mode === "upload" ? T.actionBase : "transparent",
              color: mode === "upload" ? "#fff" : T.textMuted,
              cursor: "pointer",
            }}
          >
            Document Upload (PDF / Word / Excel)
          </button>
        </div>
      </div>

      {/* Batch Onboarding Completed Summary */}
      {batchSummary && (
        <div
          className="fade-in"
          style={{
            background: T.okBg,
            border: `1px solid ${T.okBorder}`,
            borderRadius: 10,
            padding: "18px 22px",
            marginBottom: 20,
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
              flexWrap: "wrap",
              marginBottom: 14,
            }}
          >
            <div>
              <div style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.okBase }}>
                ✓ Onboarded {batchSummary.total_funds_onboarded}{" "}
                {batchSummary.total_funds_onboarded === 1 ? "Fund" : "Funds"} from{" "}
                {batchSummary.entity_name} ({batchSummary.form_type})
              </div>
              <div style={{ ...SANS, fontSize: 12, color: T.textPrimary, marginTop: 4 }}>
                {batchSummary.filing_purpose} ·{" "}
                <strong>{batchSummary.total_statements}</strong> GAAP statements ·{" "}
                <strong>{batchSummary.total_notes}</strong> Notes analyzed with monikers ·{" "}
                <strong>{batchSummary.total_tsr_documents}</strong> Share-Class TSRs built
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              {onBackToDashboard && (
                <button
                  onClick={onBackToDashboard}
                  style={{
                    ...SANS,
                    fontSize: 12.5,
                    fontWeight: 700,
                    padding: "9px 16px",
                    borderRadius: 7,
                    border: `1px solid ${T.okBorder}`,
                    background: "#fff",
                    color: T.textPrimary,
                    cursor: "pointer",
                  }}
                >
                  View on Fund Dashboard
                </button>
              )}
              {batchSummary.funds[0] && (
                <button
                  onClick={() =>
                    onOpenFundWorkspace
                      ? onOpenFundWorkspace(batchSummary.funds[0].fund_id, "statements")
                      : onOpenSidewinder(batchSummary.funds[0].document_id)
                  }
                  className="glow-btn"
                  style={{
                    ...SANS,
                    fontSize: 12.5,
                    fontWeight: 700,
                    padding: "9px 16px",
                    borderRadius: 7,
                    border: "none",
                    background: T.actionBase,
                    color: "#fff",
                    cursor: "pointer",
                  }}
                >
                  Open Fund Workspace →
                </button>
              )}
            </div>
          </div>

          <div
            style={{
              background: "#fff",
              border: `1px solid ${T.okBorder}`,
              borderRadius: 8,
              overflow: "hidden",
            }}
          >
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
              <thead>
                <tr style={{ background: T.appBg, borderBottom: `1px solid ${T.border}` }}>
                  {["Fund", "GAAP Statements", "Notes & Monikers", "Class TSRs (Rule 30e-1)", ""].map(
                    (h) => (
                      <th
                        key={h}
                        style={{
                          ...SANS,
                          fontSize: 10,
                          fontWeight: 700,
                          color: T.textMuted,
                          textTransform: "uppercase",
                          padding: "8px 12px",
                          textAlign: "left",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {h}
                      </th>
                    )
                  )}
                </tr>
              </thead>
              <tbody>
                {batchSummary.funds.map((f) => (
                  <tr key={f.fund_id} style={{ borderBottom: `1px solid ${T.border}` }}>
                    <td style={{ padding: "10px 12px" }}>
                      <div style={{ ...SANS, fontWeight: 700, color: T.textPrimary }}>
                        {f.fund_name}
                      </div>
                      <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                        {f.fund_code} · {f.lifecycle_status}
                      </div>
                    </td>
                    <td style={{ ...MONO, padding: "10px 12px", fontWeight: 600, whiteSpace: "nowrap" }}>
                      {f.statement_count}
                    </td>
                    <td style={{ ...MONO, padding: "10px 12px", whiteSpace: "nowrap" }}>
                      {f.note_count} {f.note_count === 1 ? "note" : "notes"} · {f.moniker_count} monikers
                    </td>
                    <td style={{ padding: "10px 12px" }}>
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
                              title={`Open ${t.title} in Fund Publishing (Sidewinder)`}
                              style={{
                                ...MONO,
                                fontSize: 10,
                                fontWeight: 700,
                                padding: "3px 7px",
                                borderRadius: 4,
                                background: T.aiBg,
                                color: T.aiBase,
                                border: `1px solid ${T.aiBorder}`,
                                cursor: "pointer",
                              }}
                            >
                              {t.class_name}
                              {t.ticker ? ` (${t.ticker})` : ""} ↗
                            </button>
                          ))}
                        </div>
                      ) : (
                        <span style={{ ...SANS, fontSize: 11, color: T.textMuted }}>—</span>
                      )}
                    </td>
                    <td style={{ padding: "10px 12px", textAlign: "right", whiteSpace: "nowrap" }}>
                      <div style={{ display: "inline-flex", gap: 6 }}>
                        {onOpenFundWorkspace && (
                          <button
                            onClick={() => onOpenFundWorkspace(f.fund_id, "statements")}
                            style={{
                              ...SANS,
                              fontSize: 11,
                              fontWeight: 700,
                              padding: "6px 10px",
                              borderRadius: 5,
                              border: `1px solid ${T.border}`,
                              background: T.cardBg,
                              color: T.textPrimary,
                              cursor: "pointer",
                            }}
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
                          style={{
                            ...SANS,
                            fontSize: 11,
                            fontWeight: 700,
                            padding: "6px 10px",
                            borderRadius: 5,
                            border: "none",
                            background: T.actionBase,
                            color: "#fff",
                            cursor: "pointer",
                          }}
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

      {/* Single Upload Result Banner */}
      {singleSummary && (
        <div
          className="fade-in"
          style={{
            background: T.okBg,
            border: `1px solid ${T.okBorder}`,
            borderRadius: 10,
            padding: "18px 22px",
            marginBottom: 20,
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
              flexWrap: "wrap",
            }}
          >
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <span style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.okBase }}>
                  ✓ Onboarded {singleSummary.fund_name} ({singleSummary.form_type})
                </span>
                {singleSummary.regulatory_regime && (
                  <span
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "2px 7px",
                      borderRadius: 4,
                      background: "#fff",
                      color: T.textPrimary,
                      border: `1px solid ${T.okBorder}`,
                    }}
                  >
                    {singleSummary.regulatory_regime}
                  </span>
                )}
                {singleSummary.fund_structure && (
                  <span
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "2px 7px",
                      borderRadius: 4,
                      background: T.actionBg,
                      color: T.actionBase,
                      border: "1px solid #bfdbfe",
                    }}
                  >
                    {singleSummary.fund_structure}
                  </span>
                )}
                {(singleSummary.source_formats ?? []).map((fmt) => (
                  <span
                    key={fmt}
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "2px 7px",
                      borderRadius: 4,
                      background: fmt === "EXCEL" ? "#ecfdf5" : fmt === "WORD" ? "#eff6ff" : "#fef2f2",
                      color: fmt === "EXCEL" ? "#047857" : fmt === "WORD" ? "#1d4ed8" : "#b91c1c",
                      border: `1px solid ${fmt === "EXCEL" ? "#a7f3d0" : fmt === "WORD" ? "#bfdbfe" : "#fecaca"}`,
                    }}
                  >
                    {fmt}
                  </span>
                ))}
              </div>
              <div style={{ ...SANS, fontSize: 12, color: T.textPrimary, marginTop: 5 }}>
                Fund <strong>{singleSummary.fund_code}</strong> · Period{" "}
                <strong>{singleSummary.period_label}</strong> ·{" "}
                <strong>{singleSummary.statement_count}</strong>{" "}
                {singleSummary.statement_count === 1 ? "statement" : "statements"} ·{" "}
                <strong>{singleSummary.note_count}</strong>{" "}
                {singleSummary.note_count === 1 ? "note" : "notes"} ·{" "}
                <strong>{singleSummary.moniker_count}</strong> monikers
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              {onBackToDashboard && (
                <button
                  onClick={onBackToDashboard}
                  style={{
                    ...SANS,
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "9px 14px",
                    borderRadius: 7,
                    border: `1px solid ${T.okBorder}`,
                    background: "#fff",
                    color: T.textPrimary,
                    cursor: "pointer",
                  }}
                >
                  View on Fund Dashboard
                </button>
              )}
              {onOpenFundWorkspace && (
                <button
                  onClick={() => onOpenFundWorkspace(singleSummary.fund_id, "statements")}
                  style={{
                    ...SANS,
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "9px 14px",
                    borderRadius: 7,
                    border: `1px solid ${T.border}`,
                    background: "#fff",
                    color: T.actionBase,
                    cursor: "pointer",
                  }}
                >
                  Open Fund Workspace →
                </button>
              )}
              <button
                onClick={() =>
                  onOpenFundWorkspace
                    ? onOpenFundWorkspace(
                        singleSummary.fund_id,
                        "publishing",
                        singleSummary.document_id
                      )
                    : onOpenSidewinder(singleSummary.document_id)
                }
                className="glow-btn"
                style={{
                  ...SANS,
                  fontSize: 12.5,
                  fontWeight: 700,
                  padding: "9px 16px",
                  borderRadius: 7,
                  border: "none",
                  background: T.actionBase,
                  color: "#fff",
                  cursor: "pointer",
                }}
              >
                Open in Sidewinder →
              </button>
            </div>
          </div>
        </div>
      )}

      {importError && (
        <div
          style={{
            background: T.errorBg,
            border: `1px solid ${T.errorBorder}`,
            color: T.errorBase,
            borderRadius: 8,
            padding: "12px 16px",
            marginBottom: 16,
            ...SANS,
            fontSize: 12,
            fontWeight: 600,
          }}
        >
          ✕ {importError}
        </div>
      )}

      {mode === "sec" ? (
        <>
          <div
            style={{
              background: T.cardBg,
              border: `1px solid ${T.border}`,
              borderRadius: 10,
              padding: 20,
              marginBottom: 20,
            }}
          >
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
              <input
                type="text"
                value={cikInput}
                onChange={(e) => setCikInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleLookup()}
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
                onClick={() => handleLookup()}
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
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  alignItems: "center",
                  flexWrap: "wrap",
                  marginTop: 12,
                }}
              >
                <span style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                  Quick CIKs:
                </span>
                {samples.map((s) => (
                  <button
                    key={s.cik}
                    onClick={() => handleLookup(s.cik)}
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

            {lookupError && (
              <div
                style={{
                  marginTop: 12,
                  color: T.errorBase,
                  ...SANS,
                  fontSize: 12,
                  fontWeight: 600,
                }}
              >
                ✕ {lookupError}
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
                    {lookupResult.registration_form &&
                      lookupResult.registration_form !== "UNKNOWN" && (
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
                    disabled={!!inspectingKey || confirmingBatch}
                    onClick={() => handleAnalyzeFiling(lookupResult.cik, "N_CSR")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "none",
                      background: T.actionBase,
                      color: "#fff",
                      cursor: inspectingKey ? "wait" : "pointer",
                    }}
                  >
                    {inspectingKey === "N_CSR"
                      ? "Analyzing Latest N-CSR..."
                      : "Analyze & Onboard Latest N-CSR"}
                  </button>
                  <button
                    disabled={!!inspectingKey || confirmingBatch}
                    onClick={() => handleAnalyzeFiling(lookupResult.cik, "PROSPECTUS")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "1px solid rgba(255,255,255,0.25)",
                      background: "rgba(255,255,255,0.1)",
                      color: "#fff",
                      cursor: inspectingKey ? "wait" : "pointer",
                    }}
                  >
                    {inspectingKey === "PROSPECTUS"
                      ? "Analyzing Prospectus..."
                      : "Analyze Latest Prospectus"}
                  </button>
                </div>
              </div>

              {/* STEP 2: Confirmation & Fund Selection Panel */}
              {inspectResult && inspectResult.cik === lookupResult.cik && (
                <div
                  className="fade-in"
                  style={{
                    padding: "20px 22px",
                    background: "#f8fafc",
                    borderBottom: `2px solid ${T.actionBase}`,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "flex-start",
                      flexWrap: "wrap",
                      gap: 12,
                      marginBottom: 14,
                    }}
                  >
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span
                          style={{
                            ...MONO,
                            fontSize: 10,
                            fontWeight: 700,
                            padding: "2px 8px",
                            borderRadius: 4,
                            background: T.actionBg,
                            color: T.actionBase,
                            border: "1px solid #bfdbfe",
                          }}
                        >
                          CONFIRM ONBOARDING
                        </span>
                        <span style={{ ...SANS, fontSize: 14, fontWeight: 700, color: T.textPrimary }}>
                          {inspectResult.filing_purpose}
                        </span>
                      </div>
                      <div style={{ ...MONO, fontSize: 11, color: T.textMuted, marginTop: 4 }}>
                        Accession {inspectResult.accession_number} ·{" "}
                        {(inspectResult.raw_size_bytes / (1024 * 1024)).toFixed(2)} MB ·{" "}
                        <strong>{inspectResult.funds.length}</strong>{" "}
                        {inspectResult.funds.length === 1 ? "fund" : "funds"} detected
                        {inspectResult.total_tsr_classes > 0
                          ? ` · ${inspectResult.total_tsr_classes} share-class TSRs detected in Item 1`
                          : ""}
                      </div>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <button
                        onClick={() =>
                          setSelectedFundIndices(inspectResult.funds.map((f) => f.index))
                        }
                        style={{
                          ...SANS,
                          fontSize: 11,
                          fontWeight: 600,
                          padding: "5px 10px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          color: T.textPrimary,
                          cursor: "pointer",
                        }}
                      >
                        Select All ({inspectResult.funds.length})
                      </button>
                      <button
                        onClick={() => setSelectedFundIndices([])}
                        style={{
                          ...SANS,
                          fontSize: 11,
                          fontWeight: 600,
                          padding: "5px 10px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          color: T.textMuted,
                          cursor: "pointer",
                        }}
                      >
                        Clear All
                      </button>
                      <button
                        onClick={() => setInspectResult(null)}
                        style={{
                          ...SANS,
                          fontSize: 11,
                          fontWeight: 600,
                          padding: "5px 10px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          color: T.textMuted,
                          cursor: "pointer",
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>

                  {/* Detected Funds Checklist */}
                  <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 16 }}>
                    {inspectResult.funds.map((fundItem) => {
                      const isSelected = selectedFundIndices.includes(fundItem.index);
                      return (
                        <div
                          key={fundItem.index}
                          style={{
                            background: isSelected ? "#fff" : "#f1f5f9",
                            border: `1px solid ${isSelected ? T.actionBase : T.border}`,
                            borderRadius: 8,
                            padding: "12px 14px",
                            opacity: isSelected ? 1 : 0.62,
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
                              onChange={() => toggleFundIndex(fundItem.index)}
                              style={{ marginTop: 3, cursor: "pointer", width: 15, height: 15 }}
                            />
                            <div style={{ flex: 1 }}>
                              <div
                                style={{
                                  ...SANS,
                                  fontSize: 13,
                                  fontWeight: 700,
                                  color: T.textPrimary,
                                }}
                              >
                                {fundItem.fund_name}
                              </div>
                              <div
                                style={{
                                  display: "flex",
                                  flexWrap: "wrap",
                                  gap: 4,
                                  marginTop: 5,
                                }}
                              >
                                {fundItem.detected_statements.map((st) => (
                                  <span
                                    key={st}
                                    style={{
                                      ...MONO,
                                      fontSize: 9.5,
                                      fontWeight: 700,
                                      padding: "2px 6px",
                                      borderRadius: 4,
                                      background: T.okBg,
                                      color: T.okBase,
                                      border: `1px solid ${T.okBorder}`,
                                    }}
                                  >
                                    {st === "FINANCIAL_HIGHLIGHTS" ? "FIN. HIGHLIGHTS" : st}
                                  </span>
                                ))}
                                {fundItem.has_notes && (
                                  <span
                                    style={{
                                      ...MONO,
                                      fontSize: 9.5,
                                      fontWeight: 700,
                                      padding: "2px 6px",
                                      borderRadius: 4,
                                      background: "#fef3c7",
                                      color: "#92400e",
                                      border: "1px solid #fcd34d",
                                    }}
                                  >
                                    NOTES + MONIKERS
                                  </span>
                                )}
                              </div>

                              {fundItem.share_classes.length > 0 && (
                                <div
                                  style={{
                                    display: "flex",
                                    flexWrap: "wrap",
                                    alignItems: "center",
                                    gap: 5,
                                    marginTop: 7,
                                  }}
                                >
                                  <span
                                    style={{
                                      ...SANS,
                                      fontSize: 10.5,
                                      fontWeight: 700,
                                      color: T.textMuted,
                                    }}
                                  >
                                    TSR Classes ({fundItem.share_classes.length}):
                                  </span>
                                  {fundItem.share_classes.map((sc, ci) => (
                                    <span
                                      key={ci}
                                      style={{
                                        ...MONO,
                                        fontSize: 9.5,
                                        fontWeight: 600,
                                        padding: "2px 7px",
                                        borderRadius: 4,
                                        background: T.aiBg,
                                        color: T.aiBase,
                                        border: `1px solid ${T.aiBorder}`,
                                      }}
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
                            onClick={() => toggleFundIndex(fundItem.index)}
                            style={{
                              ...SANS,
                              fontSize: 11,
                              fontWeight: 600,
                              padding: "4px 10px",
                              borderRadius: 5,
                              border: `1px solid ${T.border}`,
                              background: "#fff",
                              color: isSelected ? T.errorBase : T.actionBase,
                              cursor: "pointer",
                              whiteSpace: "nowrap",
                            }}
                          >
                            {isSelected ? "Remove" : "Include"}
                          </button>
                        </div>
                      );
                    })}
                  </div>

                  {/* Confirmation Action Bar */}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 12,
                      paddingTop: 12,
                      borderTop: `1px solid ${T.border}`,
                    }}
                  >
                    <label
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        ...SANS,
                        fontSize: 12,
                        color: T.textPrimary,
                        fontWeight: 600,
                        cursor: inspectResult.will_build_tsr ? "pointer" : "default",
                        opacity: inspectResult.will_build_tsr ? 1 : 0.65,
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={buildTsrPerClass && inspectResult.will_build_tsr}
                        disabled={!inspectResult.will_build_tsr}
                        onChange={(e) => setBuildTsrPerClass(e.target.checked)}
                      />
                      {inspectResult.will_build_tsr
                        ? `Build Tailored Shareholder Report (TSR) for each share class (${selectedTsrCount} TSRs)`
                        : "Per-class TSR generation applies to Form N-1A N-CSR filings with Item 1 TSRs"}
                    </label>

                    <button
                      disabled={confirmingBatch || selectedFundIndices.length === 0}
                      onClick={handleConfirmBatchImport}
                      className="glow-btn"
                      style={{
                        ...SANS,
                        fontSize: 13,
                        fontWeight: 700,
                        padding: "10px 20px",
                        borderRadius: 7,
                        border: "none",
                        background:
                          selectedFundIndices.length === 0 || confirmingBatch
                            ? T.textMuted
                            : T.actionBase,
                        color: "#fff",
                        cursor:
                          selectedFundIndices.length === 0 || confirmingBatch
                            ? "not-allowed"
                            : "pointer",
                      }}
                    >
                      {confirmingBatch
                        ? `Onboarding ${selectedFundIndices.length} Funds & Analyzing Notes...`
                        : `Confirm & Onboard ${selectedFundIndices.length} ${
                            selectedFundIndices.length === 1 ? "Fund" : "Funds"
                          }${
                            buildTsrPerClass && selectedTsrCount > 0
                              ? ` (+ ${selectedTsrCount} Class TSRs)`
                              : ""
                          } →`}
                    </button>
                  </div>
                </div>
              )}

              <div style={{ overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                  <thead>
                    <tr style={{ background: T.appBg, borderBottom: `1px solid ${T.border}` }}>
                      {["Category", "Form", "Filed", "Report Date", "Accession", "Primary Doc", ""].map(
                        (h) => (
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
                        )
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {lookupResult.filings.map((f: any) => {
                      const isPros = f.filing_category === "PROSPECTUS";
                      const scanning = inspectingKey === f.accession_number;
                      return (
                        <tr
                          key={f.accession_number}
                          style={{ borderBottom: `1px solid ${T.border}` }}
                        >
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
                          <td style={{ ...MONO, fontWeight: 700, padding: "10px 14px" }}>
                            {f.form_type}
                          </td>
                          <td style={{ ...MONO, padding: "10px 14px", color: T.textPrimary }}>
                            {f.filing_date || "—"}
                          </td>
                          <td style={{ ...MONO, padding: "10px 14px", color: T.textMuted }}>
                            {f.report_date || "—"}
                          </td>
                          <td style={{ ...MONO, fontSize: 11, padding: "10px 14px", color: T.textMuted }}>
                            {f.accession_number}
                          </td>
                          <td
                            style={{
                              ...MONO,
                              fontSize: 11,
                              padding: "10px 14px",
                              maxWidth: 200,
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                            }}
                          >
                            <a
                              href={f.source_url}
                              target="_blank"
                              rel="noreferrer"
                              style={{ color: T.actionBase, textDecoration: "none" }}
                            >
                              {f.primary_document} ↗
                            </a>
                          </td>
                          <td style={{ padding: "10px 14px", textAlign: "right", whiteSpace: "nowrap" }}>
                            <button
                              disabled={!!inspectingKey || confirmingBatch}
                              onClick={() =>
                                handleAnalyzeFiling(
                                  lookupResult.cik,
                                  f.filing_category,
                                  f.accession_number
                                )
                              }
                              style={{
                                ...SANS,
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "6px 12px",
                                borderRadius: 5,
                                border: "none",
                                background: scanning ? T.textMuted : T.actionBase,
                                color: "#fff",
                                cursor: inspectingKey ? "wait" : "pointer",
                              }}
                            >
                              {scanning ? "Scanning Filing..." : "Analyze & Onboard →"}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                    {lookupResult.filings.length === 0 && (
                      <tr>
                        <td
                          colSpan={7}
                          style={{
                            padding: 32,
                            textAlign: "center",
                            color: T.textMuted,
                            ...SANS,
                          }}
                        >
                          No matching HTML N-CSR or Prospectus filings found for this CIK.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      ) : (
        <form
          onSubmit={handleUploadSubmit}
          style={{
            background: T.cardBg,
            border: `1px solid ${T.border}`,
            borderRadius: 10,
            padding: 24,
            maxWidth: 920,
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "flex-start",
              gap: 12,
              flexWrap: "wrap",
              marginBottom: 18,
            }}
          >
            <div>
              <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary }}>
                Onboard Fund via PDF, Word, or Excel
              </div>
              <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginTop: 3 }}>
                Supports Exempt Private Funds, Offshore / Non-U.S. vehicles, Non-SEC Institutional funds, and SEC Registered funds (OEF, ETF, CEF, BDC, Interval, UIT). No SEC CIK required.
              </div>
            </div>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {[
                { label: ".PDF", bg: "#fef2f2", color: "#b91c1c", border: "#fecaca" },
                { label: ".DOCX", bg: "#eff6ff", color: "#1d4ed8", border: "#bfdbfe" },
                { label: ".XLSX / .XLSM", bg: "#ecfdf5", color: "#047857", border: "#a7f3d0" },
              ].map((b) => (
                <span
                  key={b.label}
                  style={{
                    ...MONO,
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "3px 8px",
                    borderRadius: 4,
                    background: b.bg,
                    color: b.color,
                    border: `1px solid ${b.border}`,
                  }}
                >
                  {b.label}
                </span>
              ))}
            </div>
          </div>

          {/* 1. Regulatory Regime Selector */}
          <div style={{ marginBottom: 18 }}>
            <label
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 700,
                color: T.textMuted,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                display: "block",
                marginBottom: 8,
              }}
            >
              1. Regulatory Regime & Registration Status
            </label>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(195px, 1fr))",
                gap: 10,
              }}
            >
              {REGIME_OPTIONS.map((opt) => {
                const active = docRegime === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => handleRegimeSelect(opt.value)}
                    style={{
                      textAlign: "left",
                      padding: "11px 13px",
                      borderRadius: 8,
                      border: `1.5px solid ${active ? T.actionBase : T.border}`,
                      background: active ? T.actionBg : "#fff",
                      cursor: "pointer",
                      transition: "all 0.15s",
                    }}
                  >
                    <div
                      style={{
                        ...SANS,
                        fontSize: 12.5,
                        fontWeight: 700,
                        color: active ? T.actionBase : T.textPrimary,
                      }}
                    >
                      {opt.label}
                    </div>
                    <div style={{ ...MONO, fontSize: 10, color: T.textMuted, marginTop: 3 }}>
                      {opt.sublabel}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 2. Fund Identity & Structure */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
              gap: 14,
              marginBottom: 14,
            }}
          >
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Fund Legal Name *
              </label>
              <input
                type="text"
                value={docFundName}
                onChange={(e) => setDocFundName(e.target.value)}
                placeholder="e.g. Apex Direct Lending Partners LP"
                required
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 11px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 13,
                  boxSizing: "border-box",
                }}
              />
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Sponsor / GP / Investment Manager
              </label>
              <input
                type="text"
                value={docSponsorName}
                onChange={(e) => setDocSponsorName(e.target.value)}
                placeholder="e.g. Apex Credit Management LLC (optional)"
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 11px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 13,
                  boxSizing: "border-box",
                }}
              />
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Fund Structure / Vehicle Type *
              </label>
              <select
                value={docStructure}
                onChange={(e) => setDocStructure(e.target.value)}
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 11px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 13,
                  background: "#fff",
                  boxSizing: "border-box",
                }}
              >
                {FUND_STRUCTURE_GROUPS.map((grp) => (
                  <optgroup key={grp.group} label={grp.group}>
                    {grp.options.map((item) => (
                      <option key={item} value={item}>
                        {item}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            </div>
          </div>

          {/* 3. Document Purpose, Reporting Period, Accounting Standard, Currency */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(195px, 1fr))",
              gap: 14,
              marginBottom: 14,
            }}
          >
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Document Type / Purpose
              </label>
              <select
                value={docPurpose}
                onChange={(e) => setDocPurpose(e.target.value as DocumentPurpose)}
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12.5,
                  background: "#fff",
                  boxSizing: "border-box",
                }}
              >
                {DOCUMENT_PURPOSE_OPTIONS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Reporting Period End Date
              </label>
              <input
                type="date"
                value={docReportDate}
                onChange={(e) => setDocReportDate(e.target.value)}
                style={{
                  ...MONO,
                  width: "100%",
                  marginTop: 4,
                  padding: "8px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12.5,
                  boxSizing: "border-box",
                }}
              />
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Accounting Framework
              </label>
              <select
                value={docAccounting}
                onChange={(e) => setDocAccounting(e.target.value)}
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12.5,
                  background: "#fff",
                  boxSizing: "border-box",
                }}
              >
                {ACCOUNTING_STANDARD_OPTIONS.map((std) => (
                  <option key={std} value={std}>
                    {std}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Base Currency
              </label>
              <select
                value={docCurrency}
                onChange={(e) => setDocCurrency(e.target.value)}
                style={{
                  ...MONO,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12.5,
                  background: "#fff",
                  boxSizing: "border-box",
                }}
              >
                {BASE_CURRENCY_OPTIONS.map((ccy) => (
                  <option key={ccy} value={ccy}>
                    {ccy}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* 4. Optional Fund Code & Publishing Mode */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 1.6fr",
              gap: 14,
              marginBottom: 18,
            }}
          >
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Fund Code / Internal ID (Optional)
              </label>
              <input
                type="text"
                value={docFundCode}
                onChange={(e) => setDocFundCode(e.target.value)}
                placeholder="Auto-generated if blank (no CIK needed)"
                style={{
                  ...MONO,
                  width: "100%",
                  marginTop: 4,
                  padding: "9px 11px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  fontSize: 12.5,
                  boxSizing: "border-box",
                }}
              />
            </div>

            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Torrance Operating Mode
              </label>
              <div style={{ display: "flex", gap: 8, marginTop: 4 }}>
                {[
                  {
                    value: "FULL" as const,
                    title: "Full Torrance Platform",
                    hint: "Statements + Notes + Controls + Sidewinder",
                  },
                  {
                    value: "SIDEWINDER_STANDALONE" as const,
                    title: "Sidewinder Standalone",
                    hint: "Excel / Doc direct to publishing (Bespoke Private)",
                  },
                ].map((m) => {
                  const active = docPublishingMode === m.value;
                  return (
                    <button
                      key={m.value}
                      type="button"
                      onClick={() => setDocPublishingMode(m.value)}
                      style={{
                        flex: 1,
                        textAlign: "left",
                        padding: "7px 10px",
                        borderRadius: 6,
                        border: `1px solid ${active ? T.actionBase : T.border}`,
                        background: active ? T.actionBg : "#fff",
                        cursor: "pointer",
                      }}
                    >
                      <div
                        style={{
                          ...SANS,
                          fontSize: 11.5,
                          fontWeight: 700,
                          color: active ? T.actionBase : T.textPrimary,
                        }}
                      >
                        {m.title}
                      </div>
                      <div style={{ ...SANS, fontSize: 10, color: T.textMuted, marginTop: 1 }}>
                        {m.hint}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* 5. Multi-file Dropzone (PDF, Word, Excel — single or combined) */}
          <div style={{ marginBottom: 18 }}>
            <label
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 700,
                color: T.textMuted,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                display: "block",
                marginBottom: 6,
              }}
            >
              2. Upload Source Documents (Single File or Combined PDF / Word + Excel) *
            </label>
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
                  appendSelectedFiles(e.dataTransfer.files);
                }
              }}
              style={{
                border: `2px dashed ${dragActive ? T.actionBase : T.border}`,
                borderRadius: 9,
                padding: "20px 18px",
                background: dragActive ? T.actionBg : "#fafbfc",
                textAlign: "center",
                transition: "all 0.15s",
              }}
            >
              <div style={{ ...SANS, fontSize: 13, fontWeight: 700, color: T.textPrimary }}>
                Drag & drop PDF, Word (.docx), or Excel (.xlsx / .xlsm) files here
              </div>
              <div style={{ ...SANS, fontSize: 12, color: T.textMuted, marginTop: 4 }}>
                Tip: Combine an <strong>Excel workbook</strong> (precision statements & schedules) with a{" "}
                <strong>PDF or Word file</strong> (Notes Library, monikers & visual styling) in one upload.
              </div>
              <div style={{ marginTop: 12 }}>
                <label
                  htmlFor="doc-upload-files"
                  style={{
                    ...SANS,
                    display: "inline-block",
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "7px 14px",
                    borderRadius: 6,
                    border: `1px solid ${T.actionBase}`,
                    background: "#fff",
                    color: T.actionBase,
                    cursor: "pointer",
                  }}
                >
                  + Select PDF / Word / Excel Files
                </label>
                <input
                  id="doc-upload-files"
                  type="file"
                  accept=".pdf,.docx,.xlsx,.xlsm"
                  multiple
                  onChange={(e) => {
                    if (e.target.files?.length) {
                      appendSelectedFiles(e.target.files);
                    }
                    e.target.value = "";
                  }}
                  style={{ display: "none" }}
                />
              </div>
            </div>

            {docFiles.length > 0 && (
              <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
                {docFiles.map((f, idx) => {
                  const badge = getFileFormatBadge(f.name);
                  return (
                    <div
                      key={`${f.name}-${idx}`}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        padding: "8px 12px",
                        background: "#fff",
                        border: `1px solid ${T.border}`,
                        borderRadius: 7,
                        gap: 10,
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                        <span
                          style={{
                            ...MONO,
                            fontSize: 10,
                            fontWeight: 700,
                            padding: "2px 7px",
                            borderRadius: 4,
                            background: badge.bg,
                            color: badge.color,
                            border: `1px solid ${badge.border}`,
                            flexShrink: 0,
                          }}
                        >
                          {badge.label}
                        </span>
                        <span
                          style={{
                            ...SANS,
                            fontSize: 12.5,
                            fontWeight: 600,
                            color: T.textPrimary,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {f.name}
                        </span>
                        <span style={{ ...MONO, fontSize: 11, color: T.textMuted, flexShrink: 0 }}>
                          {(f.size / 1024).toFixed(1)} KB
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => removeSelectedFile(idx)}
                        style={{
                          ...SANS,
                          fontSize: 11,
                          fontWeight: 700,
                          color: T.errorBase,
                          background: "none",
                          border: "none",
                          cursor: "pointer",
                          padding: "2px 6px",
                        }}
                      >
                        ✕ Remove
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 12,
              paddingTop: 14,
              borderTop: `1px solid ${T.border}`,
            }}
          >
            <div style={{ ...SANS, fontSize: 11.5, color: T.textMuted }}>
              Extracts statements, Notes Library, dynamic monikers, and Sidewinder Typst IR automatically.
            </div>
            <button
              type="submit"
              disabled={uploading || docFiles.length === 0 || !docFundName.trim()}
              className="glow-btn"
              style={{
                ...SANS,
                fontSize: 13,
                fontWeight: 700,
                padding: "10px 20px",
                borderRadius: 7,
                border: "none",
                background:
                  uploading || docFiles.length === 0 || !docFundName.trim()
                    ? T.textMuted
                    : T.actionBase,
                color: "#fff",
                cursor:
                  uploading || docFiles.length === 0 || !docFundName.trim()
                    ? "not-allowed"
                    : "pointer",
              }}
            >
              {uploading
                ? "Parsing Documents & Compiling Sidewinder..."
                : `Onboard Fund from ${docFiles.length || ""} Document${docFiles.length === 1 ? "" : "s"} →`}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
