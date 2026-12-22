import React, { useState, useEffect, useRef } from "react";
import { T, MONO, SANS } from "../../theme/tokens";
import type { FundSeed } from "../../types";
import type { ApiDocumentWorkspaceResponse } from "../../lib/fundMapper";

const TYPE_LABELS: Record<string, string> = {
  SOA: "Balance Sheet",
  SOO: "Operations",
  SCNA: "Changes in Net Assets",
  FINANCIAL_HIGHLIGHTS: "Highlights",
  SOI: "Investments",
  FEE_TABLE: "Fee Table",
  EXPENSE_EXAMPLE: "Expense Example",
  PERFORMANCE_TABLE: "Performance",
  OTHER: "Schedule",
};

export function RealFinancialStatementsView({
  fund,
  primaryDocument,
  loading,
  onOpenPublishing,
  onDownloadPdf,
  onOpenSettings,
  templateName,
}: {
  fund: FundSeed;
  primaryDocument: ApiDocumentWorkspaceResponse | null;
  loading: boolean;
  onOpenPublishing?: () => void;
  onDownloadPdf?: () => void;
  onOpenSettings?: () => void;
  templateName?: string;
}) {
  const statements = primaryDocument?.statements ?? [];
  const [selectedId, setSelectedId] = useState<string | null>(statements[0]?.id ?? null);
  const [selectedLine, setSelectedLine] = useState<any | null>(null);
  const tableWrapRef = useRef<HTMLDivElement | null>(null);
  const [hasHorizontalOverflow, setHasHorizontalOverflow] = useState(false);

  useEffect(() => {
    if (statements.length > 0 && !statements.some((s) => s.id === selectedId)) {
      setSelectedId(statements[0].id);
    }
  }, [statements, selectedId]);

  useEffect(() => {
    setSelectedLine(null);
  }, [selectedId]);

  const activeStmt = statements.find((s) => s.id === selectedId) ?? statements[0] ?? null;

  useEffect(() => {
    const el = tableWrapRef.current;
    if (!el) return;
    const check = () => setHasHorizontalOverflow(el.scrollWidth > el.clientWidth + 4);
    check();
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => ro.disconnect();
  }, [activeStmt?.id]);

  const rawCols = activeStmt?.columns_json || [];
  const maxValCount = Math.max(
    1,
    ...(activeStmt?.lines.map((ln) => ln.values_json?.length || 0) || [0])
  );
  const firstHeaderText = (rawCols[0] || "").trim();
  const isTransposedMetricHeader =
    activeStmt?.statement_type === "FINANCIAL_HIGHLIGHTS" &&
    /net asset value|net investment income|total return|beginning of period/i.test(firstHeaderText);

  const firstColIsStub =
    !isTransposedMetricHeader &&
    (rawCols.length >= maxValCount + 1 ||
      (rawCols.length > 0 &&
        /^(line\s+item|account|item|period|share\s+class|statistic|fund|security)/i.test(firstHeaderText)));

  const labelHeader = firstColIsStub
    ? rawCols[0] || "Line Item"
    : activeStmt?.statement_type === "FINANCIAL_HIGHLIGHTS"
      ? "Period / Share Class"
      : "Line Item";

  const valueHeaders = firstColIsStub
    ? Array.from({ length: maxValCount }, (_, idx) => rawCols[idx + 1] || (maxValCount === 1 ? "Amount" : `Col ${idx + 1}`))
    : Array.from({ length: maxValCount }, (_, idx) => rawCols[idx] || `Col ${idx + 1}`);

  const isWideTable = hasHorizontalOverflow;

  const displaySubtitle = (() => {
    const rawSub = activeStmt?.subtitle || "";
    if (activeStmt?.statement_type === "FINANCIAL_HIGHLIGHTS") {
      const cleaned = rawSub.replace(/\s*·?\s*\(\$ in thousands\)/gi, "").trim();
      return cleaned || "Per share data & ratios";
    }
    return rawSub;
  })();

  const handleExportCsv = () => {
    if (!activeStmt) return;
    const cols = [labelHeader, ...valueHeaders];
    const rows = [
      cols,
      ...activeStmt.lines.map((ln) => [
        `${"  ".repeat(ln.indent_level)}${ln.label}`,
        ...(ln.values_json || []),
      ]),
    ];
    const csv = rows
      .map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(","))
      .join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${fund.fund_id}_${activeStmt.statement_type.toLowerCase()}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", color: T.textMuted, ...SANS }}>
        Loading canonical GAAP statements from PostgreSQL...
      </div>
    );
  }

  if (!primaryDocument || statements.length === 0) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
        <div style={{ maxWidth: 460, textAlign: "center", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28 }}>
          <div style={{ fontSize: 32, marginBottom: 10 }}>📑</div>
          <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
            No Financial Statements Generated Yet
          </div>
          <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 16 }}>
            Upload a raw Trial Balance in Data Explorer or import an SEC/document filing to populate canonical statements in the `fs` schema.
          </div>
          {onOpenPublishing && (
            <button
              onClick={onOpenPublishing}
              style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "8px 16px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
            >
              Open Publishing (Sidewinder)
            </button>
          )}
        </div>
      </div>
    );
  }

  const cleanVal = (raw: string) =>
    String(raw ?? "")
      .replace(/\(\s+/g, "(")
      .replace(/\s+\)/g, ")")
      .trim();

  return (
    <div style={{ display: "flex", flex: 1, overflow: "hidden", background: T.appBg }}>
      {/* Left Statement Navigator */}
      <div
        style={{
          width: 265,
          background: T.cardBg,
          borderRight: `1px solid ${T.border}`,
          display: "flex",
          flexDirection: "column",
          overflowY: "auto",
          flexShrink: 0,
        }}
      >
        <div style={{ padding: "14px 16px", borderBottom: `1px solid ${T.border}` }}>
          <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: T.textMuted }}>
            Canonical Statements ({statements.length})
          </div>
          {templateName && (
            <div style={{ ...SANS, fontSize: 11, color: T.aiBase, fontWeight: 600, marginTop: 4 }}>
              Template: {templateName}
            </div>
          )}
        </div>
        <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
          {statements.map((stmt) => {
            const active = stmt.id === activeStmt?.id;
            return (
              <button
                key={stmt.id}
                onClick={() => setSelectedId(stmt.id)}
                style={{
                  textAlign: "left",
                  padding: "10px 12px",
                  borderRadius: 8,
                  border: `1px solid ${active ? T.actionBase : T.border}`,
                  background: active ? T.actionBg : "#fff",
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                  <span style={{ ...MONO, fontSize: 9.5, fontWeight: 700, color: active ? T.actionBase : T.textMuted }}>
                    {TYPE_LABELS[stmt.statement_type] || stmt.statement_type}
                  </span>
                  <span style={{ ...MONO, fontSize: 9.5, color: T.textMuted }}>
                    {stmt.lines.length} rows
                  </span>
                </div>
                <div style={{ ...SANS, fontSize: 12, fontWeight: active ? 700 : 600, color: T.textPrimary, marginTop: 3 }}>
                  {stmt.title}
                </div>
              </button>
            );
          })}
        </div>
        <div style={{ marginTop: "auto", padding: 12, borderTop: `1px solid ${T.border}`, background: "#f8fafc" }}>
          <div style={{ ...SANS, fontSize: 11, color: T.textMuted, lineHeight: 1.4 }}>
            💡 Click any statement row to inspect its <strong>raw GL provenance &amp; Largest-Remainder lineage</strong>.
          </div>
        </div>
      </div>

      {/* Center Statement Table */}
      <div style={{ flex: 1, overflowY: "auto", padding: 20, minWidth: 0 }}>
        {activeStmt && (
          <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden", boxShadow: "0 1px 3px rgba(0,0,0,0.04)" }}>
            <div
              style={{
                padding: "16px 20px",
                borderBottom: `1px solid ${T.border}`,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "flex-start",
                gap: 16,
                background: "#fafbfc",
                flexWrap: "wrap",
              }}
            >
              <div style={{ minWidth: 0, flex: 1 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4, flexWrap: "wrap" }}>
                  <span
                    style={{
                      ...MONO,
                      fontSize: 10,
                      fontWeight: 700,
                      padding: "2px 7px",
                      borderRadius: 4,
                      background:
                        activeStmt.source_type === "excel_binding"
                          ? "#ecfdf5"
                          : activeStmt.source_type === "core_fs"
                            ? "#eef2ff"
                            : T.okBg,
                      color:
                        activeStmt.source_type === "excel_binding"
                          ? "#047857"
                          : activeStmt.source_type === "core_fs"
                            ? "#3730a3"
                            : T.okBase,
                      border: `1px solid ${
                        activeStmt.source_type === "excel_binding"
                          ? "#a7f3d0"
                          : activeStmt.source_type === "core_fs"
                            ? "#c7d2fe"
                            : T.okBorder
                      }`,
                    }}
                  >
                    {activeStmt.source_type === "excel_binding"
                      ? `EXCEL DIRECT · ${primaryDocument.sec_form || "Workbook"}`
                      : activeStmt.source_type === "core_fs"
                        ? primaryDocument.sec_form
                          ? `DOCUMENT UPLOAD · ${primaryDocument.sec_form}`
                          : "STP ENGINE · LIVE FROM RAW GL"
                        : `SEC EDGAR · ${primaryDocument.sec_form || "N-CSR"}`}
                  </span>
                  <span style={{ ...MONO, fontSize: 11, color: T.textMuted }}>
                    {fund.fund_id} · {primaryDocument.period_label}
                  </span>
                  {isWideTable && (
                    <span
                      style={{
                        ...SANS,
                        fontSize: 10.5,
                        fontWeight: 600,
                        padding: "2px 7px",
                        borderRadius: 4,
                        background: T.actionBg,
                        color: T.actionBase,
                      }}
                    >
                      ↔ Scroll horizontally ({valueHeaders.length} columns)
                    </span>
                  )}
                </div>
                <h2 style={{ ...SANS, margin: 0, fontSize: 18, fontWeight: 700, color: T.textPrimary }}>
                  {activeStmt.title}
                </h2>
                <div style={{ ...SANS, fontSize: 12, color: T.textMuted, marginTop: 3, lineHeight: 1.4 }}>
                  {fund.name}
                  {displaySubtitle ? ` — ${displaySubtitle}` : ""}
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0, flexWrap: "wrap" }}>
                {onOpenSettings && (
                  <button
                    onClick={onOpenSettings}
                    style={{
                      ...SANS,
                      fontSize: 11.5,
                      fontWeight: 700,
                      padding: "6px 12px",
                      borderRadius: 6,
                      border: `1px solid ${T.aiBorder}`,
                      background: T.aiBg,
                      color: T.aiBase,
                      cursor: "pointer",
                      whiteSpace: "nowrap",
                    }}
                  >
                    ⚙ Edit Template &amp; Scale
                  </button>
                )}
                <button
                  onClick={handleExportCsv}
                  style={{
                    ...SANS,
                    fontSize: 11.5,
                    fontWeight: 600,
                    padding: "6px 12px",
                    borderRadius: 6,
                    border: `1px solid ${T.border}`,
                    background: T.cardBg,
                    color: T.textPrimary,
                    cursor: "pointer",
                    whiteSpace: "nowrap",
                  }}
                >
                  ↓ Export CSV
                </button>
                {onDownloadPdf && (
                  <button
                    onClick={onDownloadPdf}
                    style={{
                      ...SANS,
                      fontSize: 11.5,
                      fontWeight: 700,
                      padding: "6px 12px",
                      borderRadius: 6,
                      border: "none",
                      background: T.actionBase,
                      color: "#fff",
                      cursor: "pointer",
                      whiteSpace: "nowrap",
                    }}
                  >
                    📄 Download Typst PDF
                  </button>
                )}
              </div>
            </div>

            {/* Canonical Statement Table */}
            <div ref={tableWrapRef} style={{ overflowX: "auto", position: "relative" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12.5 }}>
                <thead>
                  <tr style={{ background: T.navyHeader, color: "#fff" }}>
                    <th
                      style={{
                        ...SANS,
                        textAlign: "left",
                        padding: "10px 18px",
                        fontSize: 11,
                        fontWeight: 700,
                        letterSpacing: "0.02em",
                        minWidth: isWideTable ? 220 : 280,
                        position: isWideTable ? "sticky" : undefined,
                        left: isWideTable ? 0 : undefined,
                        zIndex: isWideTable ? 2 : undefined,
                        background: T.navyHeader,
                        boxShadow: isWideTable ? "2px 0 4px rgba(0,0,0,0.12)" : undefined,
                      }}
                    >
                      {labelHeader}
                    </th>
                    {valueHeaders.map((col, idx) => (
                      <th
                        key={idx}
                        style={{
                          ...SANS,
                          textAlign: "right",
                          padding: "10px 14px",
                          fontSize: 11,
                          fontWeight: 700,
                          minWidth: isWideTable ? 115 : 130,
                          maxWidth: 210,
                          lineHeight: 1.3,
                        }}
                      >
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {activeStmt.lines.map((ln, rIdx) => {
                    const isSection = ln.row_type === "section_header";
                    const isTotal = ln.row_type === "total";
                    const isSubtotal = ln.row_type === "subtotal";
                    const isSelected = selectedLine?.id === ln.id;
                    const lin = (ln.source_lineage_json || {}) as Record<string, any>;
                    const hasLrAdj =
                      lin.rounding_adjustment && Number(lin.rounding_adjustment) !== 0;
                    const bg = isSelected
                      ? "#eef2ff"
                      : isSection
                        ? "#f1f5f9"
                        : isTotal
                          ? "#f8fafc"
                          : rIdx % 2 === 1
                            ? "#fcfdfe"
                            : "#ffffff";

                    return (
                      <tr
                        key={ln.id}
                        onClick={() => {
                          if (!isSection) setSelectedLine(ln);
                        }}
                        style={{
                          background: bg,
                          cursor: isSection ? "default" : "pointer",
                          borderTop: isTotal || isSubtotal ? `1px solid ${T.textPrimary}` : undefined,
                          borderBottom: isTotal
                            ? `3px double ${T.textPrimary}`
                            : `1px solid ${T.border}`,
                        }}
                      >
                        <td
                          style={{
                            ...SANS,
                            padding: isSection ? "9px 18px" : "8px 18px",
                            paddingLeft: 18 + (ln.indent_level || 0) * 16,
                            fontWeight: isSection || isTotal || isSubtotal ? 700 : 400,
                            color: isSection ? T.navyHeader : T.textPrimary,
                            fontSize: isSection ? 12 : 12.5,
                            position: isWideTable ? "sticky" : undefined,
                            left: isWideTable ? 0 : undefined,
                            zIndex: isWideTable ? 1 : undefined,
                            background: bg,
                            boxShadow: isWideTable ? "2px 0 4px rgba(15,23,42,0.06)" : undefined,
                          }}
                        >
                          <span>{ln.label}</span>
                          {hasLrAdj && (
                            <span
                              title="Largest Remainder auto-footing residual distributed here"
                              style={{
                                ...MONO,
                                fontSize: 9.5,
                                fontWeight: 700,
                                marginLeft: 8,
                                padding: "1px 5px",
                                borderRadius: 4,
                                background: "#fef3c7",
                                color: "#92400e",
                              }}
                            >
                              LR {Number(lin.rounding_adjustment) > 0 ? `+${lin.rounding_adjustment}` : lin.rounding_adjustment}
                            </span>
                          )}
                        </td>
                        {valueHeaders.map((_, cIdx) => {
                          const val = cleanVal(ln.values_json?.[cIdx] ?? "");
                          return (
                            <td
                              key={cIdx}
                              style={{
                                ...MONO,
                                textAlign: "right",
                                padding: "8px 14px",
                                fontWeight: isTotal || isSubtotal ? 700 : 400,
                                color: T.textPrimary,
                                whiteSpace: "nowrap",
                                fontSize: 12,
                              }}
                            >
                              {val}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Right Cell-Level GL Provenance & Lineage Drawer */}
      {selectedLine && (
        <div
          style={{
            width: 340,
            background: T.cardBg,
            borderLeft: `1px solid ${T.border}`,
            display: "flex",
            flexDirection: "column",
            overflowY: "auto",
            flexShrink: 0,
          }}
        >
          <div style={{ padding: "14px 16px", background: T.navyHeader, color: "#fff", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <div style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", color: "#93c5fd" }}>
                Cell-Level Data Lineage
              </div>
              <div style={{ ...SANS, fontSize: 13, fontWeight: 700, marginTop: 2 }}>
                {selectedLine.label}
              </div>
            </div>
            <button
              onClick={() => setSelectedLine(null)}
              style={{ background: "none", border: "none", color: "#cbd5e1", cursor: "pointer", fontSize: 16 }}
            >
              ✕
            </button>
          </div>
          <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ background: T.appBg, border: `1px solid ${T.border}`, borderRadius: 8, padding: 10 }}>
              <div style={{ ...SANS, fontSize: 10, fontWeight: 700, color: T.textMuted, textTransform: "uppercase" }}>
                Formatted Display Value
              </div>
              <div style={{ ...MONO, fontSize: 18, fontWeight: 700, color: T.navyHeader, marginTop: 2 }}>
                {selectedLine.values_json?.[0] || "—"}
              </div>
              {selectedLine.source_lineage_json?.raw_exact_total && (
                <div style={{ ...MONO, fontSize: 11, color: T.textMuted, marginTop: 4 }}>
                  Exact Unrounded: ${Number(selectedLine.source_lineage_json.raw_exact_total).toLocaleString("en-US", { minimumFractionDigits: 2 })}
                </div>
              )}
            </div>

            {selectedLine.source_lineage_json?.rule_id && (
              <div style={{ ...SANS, fontSize: 11.5, color: T.textMuted, display: "flex", flexDirection: "column", gap: 3 }}>
                <div><strong>Mapping Rule:</strong> <code style={MONO}>{selectedLine.source_lineage_json.rule_id}</code></div>
                <div><strong>Unit Scale:</strong> <code style={MONO}>{selectedLine.source_lineage_json.unit_scale}</code></div>
                <div><strong>Rounding:</strong> <code style={MONO}>{selectedLine.source_lineage_json.rounding_method}</code></div>
              </div>
            )}

            {selectedLine.source_lineage_json?.formula && (
              <div style={{ background: "#0f172a", color: "#93c5fd", padding: "8px 10px", borderRadius: 6, ...MONO, fontSize: 11 }}>
                = {selectedLine.source_lineage_json.formula}
              </div>
            )}

            {Array.isArray(selectedLine.source_lineage_json?.raw_accounts) &&
              selectedLine.source_lineage_json.raw_accounts.length > 0 && (
                <div>
                  <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", marginBottom: 6 }}>
                    Contributing Raw GL Accounts ({selectedLine.source_lineage_json.raw_accounts.length})
                  </div>
                  {selectedLine.source_lineage_json.raw_accounts.map((acct: any, i: number) => (
                    <div
                      key={i}
                      style={{
                        padding: "8px 10px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        background: "#fff",
                        marginBottom: 6,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                        <span style={{ ...MONO, fontSize: 11, fontWeight: 700, color: T.actionBase }}>
                          {acct.account_code}
                        </span>
                        <span style={{ ...MONO, fontSize: 11, fontWeight: 700, color: T.textPrimary }}>
                          ${Number(acct.mapped_amount).toLocaleString("en-US", { minimumFractionDigits: 2 })}
                        </span>
                      </div>
                      <div style={{ ...SANS, fontSize: 11, color: T.textMuted, marginTop: 2 }}>
                        {acct.account_name}
                      </div>
                    </div>
                  ))}
                </div>
              )}
          </div>
        </div>
      )}
    </div>
  );
}
