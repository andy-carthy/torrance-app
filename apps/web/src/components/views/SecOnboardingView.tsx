import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { T, MONO, SANS } from "../../theme/tokens";
import { apiClient, getStoredAccessToken } from "../../lib/api";

type FilingCategory = "N_CSR" | "PROSPECTUS";

interface OnboardingResult {
  fund_id: string;
  fund_code: string;
  fund_name: string;
  lifecycle_status: string;
  period_id: string;
  period_label: string;
  sec_filing_id: string;
  form_type: string;
  filing_category: FilingCategory;
  document_id: string;
  style_library_id: string;
  statement_count: number;
  note_count: number;
  moniker_count: number;
  steps_completed: string[];
}

interface DiscoveredFund {
  index: number;
  fund_name: string;
  detected_statements: string[];
  has_notes: boolean;
  is_combined_trust: boolean;
}

interface InspectResult {
  cik: string;
  entity_name: string;
  accession_number: string;
  form_type: string;
  filing_category: FilingCategory;
  raw_size_bytes: number;
  funds: DiscoveredFund[];
}

export function SecOnboardingView({
  onOpenSidewinder,
}: {
  onOpenSidewinder: (documentId: string) => void;
}) {
  const [mode, setMode] = useState<"sec" | "upload">("sec");
  const [cikInput, setCikInput] = useState("0000036405");
  const [categoryFilter, setCategoryFilter] = useState<"ALL" | FilingCategory>("ALL");
  const [lookupResult, setLookupResult] = useState<any | null>(null);
  const [lookupLoading, setLookupLoading] = useState(false);
  const [lookupError, setLookupError] = useState<string | null>(null);

  const [inspectingAcc, setInspectingAcc] = useState<string | null>(null);
  const [inspectResult, setInspectResult] = useState<InspectResult | null>(null);

  const [importingAcc, setImportingAcc] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [summary, setSummary] = useState<OnboardingResult | null>(null);

  // Upload fallback state
  const [uploadCik, setUploadCik] = useState("0000999001");
  const [uploadEntity, setUploadEntity] = useState("Torrance Demo Mutual Fund");
  const [uploadCategory, setUploadCategory] = useState<FilingCategory>("N_CSR");
  const [uploadForm, setUploadForm] = useState("N-CSR");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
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

  const handleInspectFiling = async (
    cik: string,
    filingCategory: FilingCategory,
    accessionNumber: string
  ) => {
    setInspectingAcc(accessionNumber);
    setImportError(null);
    try {
      const { data, error } = await apiClient.GET("/api/v1/onboarding/sec/inspect", {
        params: {
          query: {
            cik,
            accession_number: accessionNumber,
            category: filingCategory,
          },
        },
      });
      if (error || !data) {
        setImportError(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "Failed to inspect SEC filing structure."
        );
      } else {
        setInspectResult(data as InspectResult);
      }
    } catch (err: any) {
      setImportError(err?.message || "Unexpected error inspecting SEC filing.");
    } finally {
      setInspectingAcc(null);
    }
  };

  const handleImportFiling = async (
    cik: string,
    filingCategory: FilingCategory,
    accessionNumber?: string,
    fundSectionIndex: number = 0
  ) => {
    const busyKey = accessionNumber ? `${accessionNumber}:${fundSectionIndex}` : filingCategory;
    setImportingAcc(busyKey);
    setImportError(null);
    setSummary(null);
    try {
      const { data, error } = await apiClient.POST("/api/v1/onboarding/sec/import", {
        body: {
          cik,
          filing_category: filingCategory,
          accession_number: accessionNumber ?? null,
          fund_section_index: fundSectionIndex,
        },
      });
      if (error || !data) {
        setImportError(
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : "Failed to import SEC filing."
        );
      } else {
        setSummary(data as OnboardingResult);
      }
    } catch (err: any) {
      setImportError(err?.message || "Unexpected error during SEC import.");
    } finally {
      setImportingAcc(null);
    }
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile) return;
    setUploading(true);
    setImportError(null);
    setSummary(null);
    try {
      const fd = new FormData();
      fd.append("cik", uploadCik);
      fd.append("entity_name", uploadEntity);
      fd.append("form_type", uploadForm);
      fd.append("filing_category", uploadCategory);
      fd.append("accession_number", `LOCAL-${Date.now()}`);
      fd.append("file", uploadFile);

      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/onboarding/sec/import-html`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: fd,
      });
      const json = await resp.json();
      if (!resp.ok) {
        setImportError(json?.detail || "Upload import failed.");
      } else {
        setSummary(json as OnboardingResult);
      }
    } catch (err: any) {
      setImportError(err?.message || "Failed to upload filing HTML.");
    } finally {
      setUploading(false);
    }
  };

  return (
    <div style={{ padding: "24px 32px", maxWidth: 1180, margin: "0 auto" }}>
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
          <div style={{ ...SANS, fontSize: 20, fontWeight: 700, color: T.textPrimary }}>
            Automated Fund Onboarding
          </div>
          <div style={{ ...SANS, fontSize: 13, color: T.textMuted, marginTop: 3 }}>
            Pull an N-CSR Shareholder Report or Statutory Prospectus directly from SEC EDGAR to
            auto-build statements, Notes Library, Style Library, and Sidewinder pages.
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
            onClick={() => setMode("sec")}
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
            onClick={() => setMode("upload")}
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
            Upload Filing HTML
          </button>
        </div>
      </div>

      {/* Onboarding Result Banner */}
      {summary && (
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
              <div style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.okBase }}>
                ✓ Imported {summary.fund_name} ({summary.form_type})
              </div>
              <div style={{ ...SANS, fontSize: 12, color: T.textPrimary, marginTop: 4 }}>
                Fund <strong>{summary.fund_code}</strong> is now in{" "}
                <span style={{ ...MONO, fontWeight: 700 }}>{summary.lifecycle_status}</span> ·{" "}
                {summary.statement_count} statements · {summary.note_count} notes ·{" "}
                {summary.moniker_count} dynamic monikers
              </div>
            </div>
            <button
              onClick={() => onOpenSidewinder(summary.document_id)}
              className="glow-btn"
              style={{
                ...SANS,
                fontSize: 13,
                fontWeight: 700,
                padding: "10px 18px",
                borderRadius: 7,
                border: "none",
                background: T.actionBase,
                color: "#fff",
                cursor: "pointer",
              }}
            >
              View in Sidewinder →
            </button>
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
              gap: 8,
              marginTop: 14,
            }}
          >
            {summary.steps_completed.map((step, i) => (
              <div
                key={i}
                style={{
                  ...SANS,
                  fontSize: 11,
                  color: T.textPrimary,
                  background: "#fff",
                  border: `1px solid ${T.okBorder}`,
                  borderRadius: 6,
                  padding: "6px 10px",
                }}
              >
                <span style={{ color: T.okBase, fontWeight: 700, marginRight: 6 }}>✓</span>
                {step}
              </div>
            ))}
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
                placeholder="Enter SEC CIK (e.g. 0000036405)"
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
                  <div style={{ ...SANS, fontSize: 16, fontWeight: 700 }}>
                    {lookupResult.entity_name}
                  </div>
                  <div style={{ ...MONO, fontSize: 11, color: "#94a3b8", marginTop: 2 }}>
                    CIK {lookupResult.cik} · {lookupResult.sic_description}
                    {lookupResult.fiscal_year_end ? ` · FYE ${lookupResult.fiscal_year_end}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    disabled={!!importingAcc}
                    onClick={() => handleImportFiling(lookupResult.cik, "N_CSR")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "none",
                      background: T.actionBase,
                      color: "#fff",
                      cursor: importingAcc ? "wait" : "pointer",
                    }}
                  >
                    {importingAcc === "N_CSR" ? "Importing N-CSR..." : "Import Latest N-CSR"}
                  </button>
                  <button
                    disabled={!!importingAcc}
                    onClick={() => handleImportFiling(lookupResult.cik, "PROSPECTUS")}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 700,
                      padding: "7px 14px",
                      borderRadius: 6,
                      border: "1px solid rgba(255,255,255,0.25)",
                      background: "rgba(255,255,255,0.1)",
                      color: "#fff",
                      cursor: importingAcc ? "wait" : "pointer",
                    }}
                  >
                    {importingAcc === "PROSPECTUS"
                      ? "Importing Prospectus..."
                      : "Import Latest Prospectus"}
                  </button>
                </div>
              </div>

              {inspectResult && inspectResult.cik === lookupResult.cik && (
                <div
                  className="fade-in"
                  style={{
                    padding: "16px 20px",
                    background: T.appBg,
                    borderBottom: `1px solid ${T.border}`,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 12,
                      flexWrap: "wrap",
                      gap: 8,
                    }}
                  >
                    <div>
                      <div style={{ ...SANS, fontSize: 13, fontWeight: 700, color: T.textPrimary }}>
                        Discovered {inspectResult.funds.length}{" "}
                        {inspectResult.funds.length === 1 ? "Fund Section" : "Funds / Series"} in{" "}
                        {inspectResult.form_type} ({inspectResult.accession_number})
                      </div>
                      <div style={{ ...MONO, fontSize: 11, color: T.textMuted, marginTop: 2 }}>
                        Full filing size: {(inspectResult.raw_size_bytes / (1024 * 1024)).toFixed(2)} MB ·
                        Item 7 GAAP statements & structured Notes indexed without truncation
                      </div>
                    </div>
                    <button
                      onClick={() => setInspectResult(null)}
                      style={{
                        ...SANS,
                        fontSize: 11,
                        fontWeight: 600,
                        padding: "4px 10px",
                        borderRadius: 5,
                        border: `1px solid ${T.border}`,
                        background: "#fff",
                        color: T.textMuted,
                        cursor: "pointer",
                      }}
                    >
                      Close
                    </button>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))",
                      gap: 10,
                    }}
                  >
                    {inspectResult.funds.map((fundItem) => {
                      const key = `${inspectResult.accession_number}:${fundItem.index}`;
                      const busy = importingAcc === key;
                      return (
                        <div
                          key={fundItem.index}
                          style={{
                            background: "#fff",
                            border: `1px solid ${T.border}`,
                            borderRadius: 8,
                            padding: "12px 14px",
                            display: "flex",
                            flexDirection: "column",
                            justifyContent: "space-between",
                            gap: 10,
                          }}
                        >
                          <div>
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
                                marginTop: 6,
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
                                    background: T.aiBg,
                                    color: T.aiBase,
                                    border: `1px solid ${T.aiBorder}`,
                                  }}
                                >
                                  NOTES
                                </span>
                              )}
                            </div>
                          </div>
                          <button
                            disabled={!!importingAcc}
                            onClick={() =>
                              handleImportFiling(
                                inspectResult.cik,
                                inspectResult.filing_category,
                                inspectResult.accession_number,
                                fundItem.index
                              )
                            }
                            style={{
                              ...SANS,
                              fontSize: 11.5,
                              fontWeight: 700,
                              padding: "7px 12px",
                              borderRadius: 6,
                              border: "none",
                              background: busy ? T.textMuted : T.actionBase,
                              color: "#fff",
                              cursor: importingAcc ? "wait" : "pointer",
                            }}
                          >
                            {busy ? "Harvesting Fund..." : "Harvest This Fund →"}
                          </button>
                        </div>
                      );
                    })}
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
                      const busy = importingAcc === `${f.accession_number}:0`;
                      const inspecting = inspectingAcc === f.accession_number;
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
                            {!isPros && (
                              <button
                                disabled={!!inspectingAcc || !!importingAcc}
                                onClick={() =>
                                  handleInspectFiling(
                                    lookupResult.cik,
                                    f.filing_category,
                                    f.accession_number
                                  )
                                }
                                style={{
                                  ...SANS,
                                  fontSize: 11,
                                  fontWeight: 600,
                                  padding: "6px 10px",
                                  borderRadius: 5,
                                  border: `1px solid ${T.border}`,
                                  background: "#fff",
                                  color: T.textPrimary,
                                  cursor: inspectingAcc ? "wait" : "pointer",
                                  marginRight: 6,
                                }}
                              >
                                {inspecting ? "Scanning..." : "Inspect Funds"}
                              </button>
                            )}
                            <button
                              disabled={!!importingAcc}
                              onClick={() =>
                                handleImportFiling(
                                  lookupResult.cik,
                                  f.filing_category,
                                  f.accession_number,
                                  0
                                )
                              }
                              style={{
                                ...SANS,
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "6px 12px",
                                borderRadius: 5,
                                border: "none",
                                background: busy ? T.textMuted : T.actionBase,
                                color: "#fff",
                                cursor: importingAcc ? "wait" : "pointer",
                              }}
                            >
                              {busy ? "Importing..." : "Import →"}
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
            maxWidth: 640,
          }}
        >
          <div style={{ ...SANS, fontSize: 14, fontWeight: 700, marginBottom: 14 }}>
            Upload SEC Filing HTML / XHTML
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 12 }}>
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                CIK
              </label>
              <input
                type="text"
                value={uploadCik}
                onChange={(e) => setUploadCik(e.target.value)}
                required
                style={{
                  ...MONO,
                  width: "100%",
                  marginTop: 4,
                  padding: "8px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                }}
              />
            </div>
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                Filing Category
              </label>
              <select
                value={uploadCategory}
                onChange={(e) => {
                  const v = e.target.value as FilingCategory;
                  setUploadCategory(v);
                  setUploadForm(v === "PROSPECTUS" ? "485BPOS" : "N-CSR");
                }}
                style={{
                  ...SANS,
                  width: "100%",
                  marginTop: 4,
                  padding: "8px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                }}
              >
                <option value="N_CSR">N-CSR (Shareholder Report)</option>
                <option value="PROSPECTUS">Prospectus (485BPOS / 497 / N-1A)</option>
              </select>
            </div>
          </div>

          <div style={{ marginBottom: 12 }}>
            <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
              Fund / Registrant Legal Name
            </label>
            <input
              type="text"
              value={uploadEntity}
              onChange={(e) => setUploadEntity(e.target.value)}
              required
              style={{
                ...SANS,
                width: "100%",
                marginTop: 4,
                padding: "8px 10px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
              }}
            />
          </div>

          <div style={{ marginBottom: 16 }}>
            <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
              HTML / XHTML Filing File
            </label>
            <input
              type="file"
              accept=".htm,.html,.xhtml"
              onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
              required
              style={{ display: "block", marginTop: 6, ...SANS, fontSize: 12 }}
            />
          </div>

          <button
            type="submit"
            disabled={uploading || !uploadFile}
            style={{
              ...SANS,
              fontSize: 13,
              fontWeight: 700,
              padding: "9px 18px",
              borderRadius: 6,
              border: "none",
              background: T.actionBase,
              color: "#fff",
              cursor: uploading ? "wait" : "pointer",
            }}
          >
            {uploading ? "Parsing & Compiling..." : "Import Filing into Sidewinder"}
          </button>
        </form>
      )}
    </div>
  );
}
