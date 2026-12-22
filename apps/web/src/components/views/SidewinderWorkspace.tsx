import React, { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { T, MONO, SANS } from "../../theme/tokens";
import { apiClient, getStoredAccessToken } from "../../lib/api";

type InspectorTab = "notes" | "statements" | "style" | "monikers";

export function SidewinderWorkspace({
  initialDocumentId,
  onGoToOnboarding,
  scopedFundId = null,
  embedded = false,
}: {
  initialDocumentId: string | null;
  onGoToOnboarding: () => void;
  scopedFundId?: string | null;
  embedded?: boolean;
}) {
  const qc = useQueryClient();
  const [selectedDocId, setSelectedDocId] = useState<string | null>(initialDocumentId);
  const [fundFilter, setFundFilter] = useState<string>("ALL");
  const [docTypeFilter, setDocTypeFilter] = useState<string>("ALL");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("notes");
  const [zoom, setZoom] = useState(100);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [deletingDoc, setDeletingDoc] = useState(false);

  // Editable draft state for Notes, Style Library, and Monikers
  const [activeNoteId, setActiveNoteId] = useState<string | null>(null);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteBody, setNoteBody] = useState("");
  const [styleDraft, setStyleDraft] = useState<Record<string, any>>({});
  const [monikerDraft, setMonikerDraft] = useState<Record<string, string>>({});
  const [savingMsg, setSavingMsg] = useState<string | null>(null);

  useEffect(() => {
    if (initialDocumentId) setSelectedDocId(initialDocumentId);
  }, [initialDocumentId]);

  const {
    data: docs = [],
    isLoading: docsLoading,
    isError: docsError,
    error: docsErrObj,
    refetch: refetchDocs,
  } = useQuery({
    queryKey: ["sidewinder-docs", scopedFundId ?? "all"],
    queryFn: async () => {
      const { data, error, response } = await apiClient.GET("/api/v1/sidewinder/documents", {
        params: scopedFundId ? { query: { fund_id: scopedFundId } } : undefined,
      });
      if (error || !data) {
        const msg =
          typeof error === "object" && error && "detail" in error
            ? String((error as any).detail)
            : response?.status === 401
              ? "Your session expired. Please sign in again."
              : `Unable to load Sidewinder documents (HTTP ${response?.status ?? "network error"}).`;
        throw new Error(msg);
      }
      return data;
    },
  });

  const uniqueFunds = (() => {
    const byId = new Map<string, { name: string; code: string }>();
    docs.forEach((d) => {
      if (!byId.has(d.fund_id)) byId.set(d.fund_id, { name: d.fund_name, code: d.fund_code });
    });
    const nameCounts = new Map<string, number>();
    byId.forEach((v) => nameCounts.set(v.name, (nameCounts.get(v.name) ?? 0) + 1));
    return Array.from(byId.entries()).map(([fid, v]) => [
      fid,
      (nameCounts.get(v.name) ?? 0) > 1 ? `${v.name} (${v.code})` : v.name,
    ] as [string, string]);
  })();

  const formatDocTypeLabel = (dt: string) => {
    if (dt === "SHAREHOLDER_REPORT") return "Shareholder Report";
    if (dt === "PROSPECTUS") return "Prospectus";
    if (dt === "FINANCIAL_STATEMENTS") return "Financial Statements";
    return dt;
  };

  const filteredDocs = docs.filter((d) => {
    if (!scopedFundId && fundFilter !== "ALL" && d.fund_id !== fundFilter) return false;
    if (docTypeFilter !== "ALL" && d.document_type !== docTypeFilter) return false;
    return true;
  });

  useEffect(() => {
    if (filteredDocs.length > 0 && !filteredDocs.some((d) => d.id === selectedDocId)) {
      setSelectedDocId(filteredDocs[0].id);
    } else if (!selectedDocId && docs.length > 0) {
      setSelectedDocId(docs[0].id);
    }
  }, [docs, filteredDocs, selectedDocId]);

  const { data: workspace } = useQuery({
    queryKey: ["sidewinder-doc", selectedDocId],
    enabled: !!selectedDocId,
    queryFn: async () => {
      const { data } = await apiClient.GET("/api/v1/sidewinder/documents/{document_id}", {
        params: { path: { document_id: selectedDocId! } },
      });
      return data ?? null;
    },
  });

  const {
    data: rendered,
    isFetching: renderingPages,
    refetch: refetchPages,
  } = useQuery({
    queryKey: ["sidewinder-pages", selectedDocId],
    enabled: !!selectedDocId,
    queryFn: async () => {
      const { data } = await apiClient.GET("/api/v1/sidewinder/documents/{document_id}/pages", {
        params: { path: { document_id: selectedDocId! } },
      });
      return data ?? null;
    },
  });

  useEffect(() => {
    if (!workspace) return;
    setStyleDraft({ ...(workspace.style_library.tokens_json || {}) });
    setMonikerDraft({ ...(workspace.moniker_values || {}) });
    if (workspace.notes.length > 0) {
      const current = workspace.notes.find((n) => n.id === activeNoteId) ?? workspace.notes[0];
      setActiveNoteId(current.id);
      setNoteTitle(current.title);
      setNoteBody(current.body_template);
    }
  }, [workspace]);

  const handleSelectNote = (noteId: string) => {
    const found = workspace?.notes.find((n) => n.id === noteId);
    if (!found) return;
    setActiveNoteId(found.id);
    setNoteTitle(found.title);
    setNoteBody(found.body_template);
  };

  const flashSaved = (msg: string) => {
    setSavingMsg(msg);
    setTimeout(() => setSavingMsg(null), 2500);
  };

  const handleSaveNote = async () => {
    if (!activeNoteId) return;
    await apiClient.PATCH("/api/v1/sidewinder/notes/{note_id}", {
      params: { path: { note_id: activeNoteId } },
      body: { title: noteTitle, body_template: noteBody },
    });
    await qc.invalidateQueries({ queryKey: ["sidewinder-doc", selectedDocId] });
    if (scopedFundId) await qc.invalidateQueries({ queryKey: ["fund-workspace", scopedFundId] });
    await refetchPages();
    flashSaved("Note saved & pages re-rendered via Typst");
  };

  const handleSaveStyle = async () => {
    if (!workspace) return;
    await apiClient.PATCH("/api/v1/sidewinder/styles/{style_library_id}", {
      params: { path: { style_library_id: workspace.style_library.id } },
      body: { tokens_json: styleDraft },
    });
    await qc.invalidateQueries({ queryKey: ["sidewinder-doc", selectedDocId] });
    if (scopedFundId) await qc.invalidateQueries({ queryKey: ["fund-workspace", scopedFundId] });
    await refetchPages();
    flashSaved("Style Library updated & pages re-rendered");
  };

  const handleSaveMonikers = async () => {
    if (!selectedDocId) return;
    await apiClient.PATCH("/api/v1/sidewinder/documents/{document_id}", {
      params: { path: { document_id: selectedDocId } },
      body: { moniker_values: monikerDraft },
    });
    await qc.invalidateQueries({ queryKey: ["sidewinder-doc", selectedDocId] });
    if (scopedFundId) await qc.invalidateQueries({ queryKey: ["fund-workspace", scopedFundId] });
    await refetchPages();
    flashSaved("Monikers updated across document");
  };

  const handleDeleteDoc = async () => {
    if (!selectedDocId) return;
    setDeletingDoc(true);
    try {
      await apiClient.DELETE("/api/v1/sidewinder/documents/{document_id}", {
        params: { path: { document_id: selectedDocId } },
      });
      setSelectedDocId(null);
      await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
      await qc.invalidateQueries({ queryKey: ["funds"] });
      if (scopedFundId) await qc.invalidateQueries({ queryKey: ["fund-workspace", scopedFundId] });
      flashSaved("Document removed");
    } finally {
      setDeletingDoc(false);
    }
  };

  const handleDownloadPdf = async () => {
    if (!selectedDocId || !workspace) return;
    setDownloadingPdf(true);
    try {
      const token = getStoredAccessToken();
      const base = import.meta.env.VITE_API_BASE_URL ?? "";
      const resp = await fetch(`${base}/api/v1/sidewinder/documents/${selectedDocId}/pdf`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) return;
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${workspace.fund_code}_${workspace.document_type.toLowerCase()}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setDownloadingPdf(false);
    }
  };

  const containerHeight = embedded ? "100%" : "calc(100vh - 52px)";

  if (docsError) {
    return (
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          height: containerHeight,
          padding: 32,
          textAlign: "center",
        }}
      >
        <div style={{ fontSize: 36, marginBottom: 10 }}>⚠️</div>
        <div style={{ ...SANS, fontSize: 18, fontWeight: 700, color: T.textPrimary }}>
          Unable to Load Sidewinder Documents
        </div>
        <div style={{ ...SANS, fontSize: 12.5, color: T.errorBase, maxWidth: 440, margin: "8px 0 18px" }}>
          {docsErrObj instanceof Error ? docsErrObj.message : "Failed to load Sidewinder documents from the API."}
        </div>
        <button
          onClick={() => refetchDocs()}
          style={{
            ...SANS,
            fontSize: 12.5,
            fontWeight: 700,
            padding: "9px 18px",
            borderRadius: 7,
            border: "none",
            background: T.actionBase,
            color: "#fff",
            cursor: "pointer",
          }}
        >
          ↻ Retry
        </button>
      </div>
    );
  }

  if (!docsLoading && docs.length === 0) {
    return (
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          height: containerHeight,
          padding: 32,
          textAlign: "center",
        }}
      >
        <div style={{ fontSize: 48, marginBottom: 12 }}>📄</div>
        <div style={{ ...SANS, fontSize: 20, fontWeight: 700, color: T.textPrimary }}>
          No Sidewinder Documents Yet
        </div>
        <div style={{ ...SANS, fontSize: 13, color: T.textMuted, maxWidth: 440, margin: "8px 0 22px" }}>
          Onboard a fund via SEC EDGAR or upload PDF, Word, or Excel documents to generate
          statements, Notes Library, Style Library, and real Typst pages.
        </div>
        <button
          onClick={onGoToOnboarding}
          style={{
            ...SANS,
            fontSize: 13,
            fontWeight: 700,
            padding: "10px 20px",
            borderRadius: 7,
            border: "none",
            background: T.actionBase,
            color: "#fff",
            cursor: "pointer",
          }}
        >
          Go to Fund Onboarding →
        </button>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: containerHeight }}>
      {/* Top Toolbar */}
      <div
        style={{
          background: T.cardBg,
          borderBottom: `1px solid ${T.border}`,
          padding: "8px 16px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 10,
          flexWrap: "nowrap",
          flexShrink: 0,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, flex: 1 }}>
          <span style={{ ...SANS, fontSize: 13, fontWeight: 700, color: T.textPrimary, whiteSpace: "nowrap", flexShrink: 0 }}>
            Sidewinder
          </span>
          {!scopedFundId && uniqueFunds.length > 1 && (
            <select
              value={fundFilter}
              onChange={(e) => setFundFilter(e.target.value)}
              style={{
                ...SANS,
                fontSize: 11.5,
                fontWeight: 600,
                padding: "5px 8px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                background: T.appBg,
                maxWidth: 185,
                flexShrink: 0,
              }}
            >
              <option value="ALL">All Funds ({uniqueFunds.length})</option>
              {uniqueFunds.map(([fid, fname]) => (
                <option key={fid} value={fid}>
                  {fname}
                </option>
              ))}
            </select>
          )}
          <select
            value={docTypeFilter}
            onChange={(e) => setDocTypeFilter(e.target.value)}
            style={{
              ...SANS,
              fontSize: 11.5,
              fontWeight: 600,
              padding: "5px 8px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              background: T.appBg,
              flexShrink: 0,
            }}
          >
            <option value="ALL">All Types ({docs.length})</option>
            <option value="SHAREHOLDER_REPORT">Financial Reports (N-CSR)</option>
            <option value="FINANCIAL_STATEMENTS">Financial Statements (Upload)</option>
            <option value="TSR">Class TSRs (Rule 30e-1)</option>
            <option value="PROSPECTUS">Prospectuses</option>
          </select>
          <select
            value={selectedDocId ?? ""}
            onChange={(e) => setSelectedDocId(e.target.value)}
            title={filteredDocs.find((d) => d.id === selectedDocId)?.title}
            style={{
              ...SANS,
              fontSize: 11.5,
              fontWeight: 600,
              padding: "5px 8px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              minWidth: 180,
              flex: "1 1 240px",
              maxWidth: 420,
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {filteredDocs.map((d) => (
              <option key={d.id} value={d.id}>
                {scopedFundId ? `${d.title} (${d.period_label})` : `${d.fund_name} — ${d.title} (${d.period_label})`}
              </option>
            ))}
          </select>
          {workspace && (
            <span
              style={{
                ...MONO,
                fontSize: 10,
                fontWeight: 700,
                padding: "3px 8px",
                borderRadius: 4,
                background: workspace.document_type === "TSR" ? T.okBg : T.aiBg,
                color: workspace.document_type === "TSR" ? T.okBase : T.aiBase,
                border: `1px solid ${workspace.document_type === "TSR" ? T.okBorder : T.aiBorder}`,
                whiteSpace: "nowrap",
                flexShrink: 0,
              }}
            >
              {workspace.document_type === "TSR"
                ? `TSR${workspace.share_class ? ` · ${workspace.share_class}` : ""}${workspace.ticker ? ` (${workspace.ticker})` : ""}`
                : formatDocTypeLabel(workspace.document_type)}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexShrink: 0 }}>
          {savingMsg && (
            <span style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.okBase, whiteSpace: "nowrap" }}>
              ✓ {savingMsg}
            </span>
          )}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 3,
              background: T.appBg,
              border: `1px solid ${T.border}`,
              borderRadius: 6,
              padding: "2px 5px",
            }}
          >
            {[75, 100, 125].map((z) => (
              <button
                key={z}
                onClick={() => setZoom(z)}
                style={{
                  ...MONO,
                  fontSize: 10,
                  fontWeight: zoom === z ? 700 : 500,
                  padding: "3px 5px",
                  borderRadius: 4,
                  border: "none",
                  background: zoom === z ? T.cardBg : "transparent",
                  color: zoom === z ? T.actionBase : T.textMuted,
                  cursor: "pointer",
                }}
              >
                {z}%
              </button>
            ))}
          </div>
          <span style={{ ...MONO, fontSize: 11, color: T.textMuted, whiteSpace: "nowrap" }}>
            {renderingPages ? "Compiling..." : `${rendered?.page_count ?? 0} ${rendered?.page_count === 1 ? "page" : "pages"}`}
          </span>
          <button
            onClick={handleDownloadPdf}
            disabled={downloadingPdf || !selectedDocId}
            style={{
              ...SANS,
              fontSize: 11.5,
              fontWeight: 700,
              padding: "6px 12px",
              borderRadius: 6,
              border: "none",
              background: T.actionBase,
              color: "#fff",
              cursor: downloadingPdf ? "wait" : "pointer",
              whiteSpace: "nowrap",
            }}
          >
            {downloadingPdf ? "Exporting..." : "↓ Print PDF"}
          </button>
          <button
            onClick={handleDeleteDoc}
            disabled={deletingDoc || !selectedDocId}
            title="Remove this document from Sidewinder"
            style={{
              ...SANS,
              fontSize: 11,
              fontWeight: 600,
              padding: "5px 8px",
              borderRadius: 5,
              border: `1px solid ${T.border}`,
              background: "#fff",
              color: T.errorBase,
              cursor: deletingDoc ? "wait" : "pointer",
              whiteSpace: "nowrap",
            }}
          >
            {deletingDoc ? "..." : "Delete"}
          </button>
        </div>
      </div>

      {/* Split Workspace: Left Inspector + Right Real-Page Typst Canvas */}
      <div style={{ display: "flex", flex: 1, overflow: "hidden" }}>
        {/* Left Inspector */}
        <aside
          style={{
            width: 390,
            flexShrink: 0,
            borderRight: `1px solid ${T.border}`,
            background: T.cardBg,
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          }}
        >
          <div
            style={{
              display: "flex",
              borderBottom: `1px solid ${T.border}`,
              background: T.appBg,
            }}
          >
            {(
              [
                ["notes", `Notes (${workspace?.notes.length ?? 0})`],
                ["statements", `Statements (${workspace?.statements.length ?? 0})`],
                ["style", "Style"],
                ["monikers", "Monikers"],
              ] as [InspectorTab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setInspectorTab(key)}
                style={{
                  ...SANS,
                  flex: 1,
                  padding: "10px 6px",
                  fontSize: 11,
                  fontWeight: inspectorTab === key ? 700 : 500,
                  color: inspectorTab === key ? T.actionBase : T.textMuted,
                  background: inspectorTab === key ? T.cardBg : "transparent",
                  border: "none",
                  borderBottom:
                    inspectorTab === key ? `2px solid ${T.actionBase}` : "2px solid transparent",
                  cursor: "pointer",
                }}
              >
                {label}
              </button>
            ))}
          </div>

          <div style={{ flex: 1, overflowY: "auto", padding: 16 }}>
            {inspectorTab === "notes" && workspace && (
              <div>
                <div style={{ marginBottom: 12 }}>
                  <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, marginBottom: 6 }}>
                    NOTES &amp; DISCLOSURES
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                    {workspace.notes.map((n) => (
                      <button
                        key={n.id}
                        onClick={() => handleSelectNote(n.id)}
                        style={{
                          ...SANS,
                          textAlign: "left",
                          padding: "8px 10px",
                          borderRadius: 6,
                          border: `1px solid ${activeNoteId === n.id ? T.actionBase : T.border}`,
                          background: activeNoteId === n.id ? T.actionBg : T.cardBg,
                          color: T.textPrimary,
                          fontSize: 12,
                          fontWeight: activeNoteId === n.id ? 700 : 500,
                          cursor: "pointer",
                        }}
                      >
                        <div>{n.title}</div>
                        <div style={{ fontSize: 10, color: T.textMuted, marginTop: 2 }}>
                          {n.category}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>

                {activeNoteId && (
                  <div style={{ borderTop: `1px solid ${T.border}`, paddingTop: 12 }}>
                    <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                      Section Title
                    </label>
                    <input
                      type="text"
                      value={noteTitle}
                      onChange={(e) => setNoteTitle(e.target.value)}
                      style={{
                        ...SANS,
                        width: "100%",
                        margin: "4px 0 10px",
                        padding: "7px 10px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        fontSize: 12,
                      }}
                    />
                    <label style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textMuted }}>
                      Body Template (supports {"{{MONIKERS}}"})
                    </label>
                    <textarea
                      rows={9}
                      value={noteBody}
                      onChange={(e) => setNoteBody(e.target.value)}
                      style={{
                        ...SANS,
                        width: "100%",
                        margin: "4px 0 10px",
                        padding: "8px 10px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        fontSize: 12,
                        lineHeight: 1.5,
                      }}
                    />
                    <button
                      onClick={handleSaveNote}
                      style={{
                        ...SANS,
                        width: "100%",
                        padding: "8px 14px",
                        borderRadius: 6,
                        border: "none",
                        background: T.actionBase,
                        color: "#fff",
                        fontSize: 12,
                        fontWeight: 700,
                        cursor: "pointer",
                      }}
                    >
                      Save Note &amp; Re-render Pages
                    </button>
                  </div>
                )}
              </div>
            )}

            {inspectorTab === "statements" && workspace && (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {workspace.statements.length === 0 && (
                  <div style={{ ...SANS, fontSize: 12, color: T.textMuted }}>
                    No tabular statements extracted from this filing.
                  </div>
                )}
                {workspace.statements.map((stmt) => (
                  <div
                    key={stmt.id}
                    style={{
                      border: `1px solid ${T.border}`,
                      borderRadius: 8,
                      padding: 12,
                      background: T.appBg,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <div style={{ ...SANS, fontSize: 12, fontWeight: 700, color: T.textPrimary }}>
                        {stmt.title}
                      </div>
                      <span
                        style={{
                          ...MONO,
                          fontSize: 9,
                          fontWeight: 700,
                          padding: "2px 6px",
                          borderRadius: 4,
                          background: T.okBg,
                          color: T.okBase,
                          border: `1px solid ${T.okBorder}`,
                        }}
                      >
                        {stmt.statement_type}
                      </span>
                    </div>
                    <div style={{ ...MONO, fontSize: 10, color: T.textMuted, marginTop: 4 }}>
                      {stmt.lines.length} rows · source: {stmt.source_type}
                    </div>
                    <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 3 }}>
                      {stmt.lines.slice(0, 6).map((ln) => (
                        <div
                          key={ln.id}
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            gap: 8,
                            fontSize: 11,
                            fontWeight: ln.row_type === "total" ? 700 : 400,
                          }}
                        >
                          <span
                            style={{
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                            }}
                          >
                            {ln.label}
                          </span>
                          <span style={{ ...MONO, flexShrink: 0 }}>{ln.values_json[0] || ""}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {inspectorTab === "style" && workspace && (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <div style={{ ...SANS, fontSize: 12, fontWeight: 700, color: T.textPrimary }}>
                  {workspace.style_library.name}
                </div>
                <div>
                  <label style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                    Font Family
                  </label>
                  <select
                    value={styleDraft.font_family || "Liberation Sans"}
                    onChange={(e) => setStyleDraft((s) => ({ ...s, font_family: e.target.value }))}
                    style={{
                      ...SANS,
                      width: "100%",
                      marginTop: 4,
                      padding: "7px 10px",
                      borderRadius: 6,
                      border: `1px solid ${T.border}`,
                      fontSize: 12,
                    }}
                  >
                    <option value="Liberation Sans">Liberation Sans (Clean Modern)</option>
                    <option value="Liberation Serif">Liberation Serif (Classic Institutional)</option>
                    <option value="DejaVu Sans Mono">DejaVu Sans Mono (Technical)</option>
                  </select>
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  {[
                    ["primary_color", "Primary / Header"],
                    ["accent_color", "Accent Rule"],
                    ["table_header_bg", "Table Header"],
                    ["table_stripe_bg", "Table Stripe"],
                  ].map(([key, label]) => (
                    <div key={key}>
                      <label style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                        {label}
                      </label>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 4 }}>
                        <input
                          type="color"
                          value={styleDraft[key] || "#0f172a"}
                          onChange={(e) => setStyleDraft((s) => ({ ...s, [key]: e.target.value }))}
                          style={{ width: 32, height: 28, border: "none", cursor: "pointer" }}
                        />
                        <span style={{ ...MONO, fontSize: 11 }}>{styleDraft[key]}</span>
                      </div>
                    </div>
                  ))}
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  <div>
                    <label style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                      Base Font (pt)
                    </label>
                    <input
                      type="number"
                      step={0.5}
                      min={7.5}
                      max={12}
                      value={styleDraft.base_font_pt ?? 9.5}
                      onChange={(e) =>
                        setStyleDraft((s) => ({ ...s, base_font_pt: Number(e.target.value) }))
                      }
                      style={{
                        ...MONO,
                        width: "100%",
                        marginTop: 4,
                        padding: "7px 8px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                      }}
                    />
                  </div>
                  <div>
                    <label style={{ ...SANS, fontSize: 11, color: T.textMuted, fontWeight: 600 }}>
                      Page Margin (in)
                    </label>
                    <input
                      type="number"
                      step={0.05}
                      min={0.4}
                      max={1.25}
                      value={styleDraft.margin_in ?? 0.75}
                      onChange={(e) =>
                        setStyleDraft((s) => ({ ...s, margin_in: Number(e.target.value) }))
                      }
                      style={{
                        ...MONO,
                        width: "100%",
                        marginTop: 4,
                        padding: "7px 8px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                      }}
                    />
                  </div>
                </div>

                <button
                  onClick={handleSaveStyle}
                  style={{
                    ...SANS,
                    width: "100%",
                    padding: "8px 14px",
                    borderRadius: 6,
                    border: "none",
                    background: T.actionBase,
                    color: "#fff",
                    fontSize: 12,
                    fontWeight: 700,
                    cursor: "pointer",
                  }}
                >
                  Apply Style Library &amp; Re-render
                </button>
              </div>
            )}

            {inspectorTab === "monikers" && workspace && (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ ...SANS, fontSize: 11, color: T.textMuted }}>
                  Dynamic variables injected across cover highlights and Notes Library templates.
                </div>
                {Object.entries(monikerDraft).map(([k, v]) => (
                  <div key={k}>
                    <label style={{ ...MONO, fontSize: 10, fontWeight: 700, color: T.aiBase }}>
                      {`{{${k}}}`}
                    </label>
                    <input
                      type="text"
                      value={v}
                      onChange={(e) =>
                        setMonikerDraft((prev) => ({ ...prev, [k]: e.target.value }))
                      }
                      style={{
                        ...SANS,
                        width: "100%",
                        marginTop: 3,
                        padding: "7px 10px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        fontSize: 12,
                      }}
                    />
                  </div>
                ))}
                <button
                  onClick={handleSaveMonikers}
                  style={{
                    ...SANS,
                    width: "100%",
                    marginTop: 6,
                    padding: "8px 14px",
                    borderRadius: 6,
                    border: "none",
                    background: T.actionBase,
                    color: "#fff",
                    fontSize: 12,
                    fontWeight: 700,
                    cursor: "pointer",
                  }}
                >
                  Update Monikers &amp; Re-render
                </button>
              </div>
            )}
          </div>
        </aside>

        {/* Center Real-Page Typst Viewport */}
        <main
          style={{
            flex: 1,
            overflowY: "auto",
            background: "#cbd5e1",
            padding: "28px 32px",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 24,
          }}
        >
          {renderingPages && !rendered && (
            <div style={{ ...SANS, color: T.textPrimary, fontWeight: 600, marginTop: 60 }}>
              Compiling real print pages via Typst...
            </div>
          )}
          {rendered?.pages.map((svg, idx) => (
            <div key={idx} style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
              <div
                className="sidewinder-page"
                style={{
                  background: "#fff",
                  boxShadow: "0 10px 30px rgba(15,23,42,0.18)",
                  borderRadius: 2,
                  width: `${Math.round(720 * (zoom / 100))}px`,
                  overflow: "hidden",
                }}
                dangerouslySetInnerHTML={{ __html: svg }}
              />
              <div style={{ ...MONO, fontSize: 10, color: "#475569", marginTop: 6 }}>
                Page {idx + 1} of {rendered.page_count} · Typst Engine
              </div>
            </div>
          ))}
        </main>
      </div>
    </div>
  );
}
