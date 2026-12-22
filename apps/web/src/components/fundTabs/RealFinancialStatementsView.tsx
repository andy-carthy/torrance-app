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
}: {
  fund: FundSeed;
  primaryDocument: ApiDocumentWorkspaceResponse | null;
  loading: boolean;
  onOpenPublishing?: () => void;
  onDownloadPdf?: () => void;
}) {
  const statements = primaryDocument?.statements ?? [];
  const [selectedId, setSelectedId] = useState<string | null>(statements[0]?.id ?? null);
  const tableWrapRef = useRef<HTMLDivElement | null>(null);
  const [hasHorizontalOverflow, setHasHorizontalOverflow] = useState(false);

  useEffect(() => {
    if (statements.length > 0 && !statements.some((s) => s.id === selectedId)) {
      setSelectedId(statements[0].id);
    }
  }, [statements, selectedId]);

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
        /^(line\s+item|account|item|period|share\s+class|statistic|fund)/i.test(firstHeaderText)));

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
        Loading harvested GAAP statements from PostgreSQL...
      </div>
    );
  }

  if (!primaryDocument || statements.length === 0) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
        <div style={{ maxWidth: 460, textAlign: "center", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28 }}>
          <div style={{ fontSize: 32, marginBottom: 10 }}>📑</div>
          <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
            No Financial Statements Harvested Yet
          </div>
          <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 16 }}>
            Import an SEC filing or upload PDF, Word, or Excel financial statements for this fund to populate canonical statements in the `fs` schema.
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
          width: 270,
          background: T.cardBg,
          borderRight: `1px solid ${T.border}`,
          display: "flex",
          flexDirection: "column",
          flexShrink: 0,
        }}
      >
        <div style={{ padding: "14px 16px", borderBottom: `1px solid ${T.border}` }}>
          <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", letterSpacing: "0.05em" }}>
            Financial Statements & Schedules
          </div>
          <div style={{ ...MONO, fontSize: 11, color: T.actionBase, marginTop: 4 }}>
            {primaryDocument.sec_form || "Financials"} · {statements.length} table{statements.length === 1 ? "" : "s"}
          </div>
        </div>
        <div style={{ flex: 1, overflowY: "auto", padding: 8 }}>
          {statements.map((stmt) => {
            const isSelected = activeStmt?.id === stmt.id;
            return (
              <button
                key={stmt.id}
                onClick={() => setSelectedId(stmt.id)}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "10px 12px",
                  marginBottom: 4,
                  borderRadius: 7,
                  border: `1px solid ${isSelected ? T.actionBase : "transparent"}`,
                  background: isSelected ? T.actionBg : "transparent",
                  cursor: "pointer",
                  transition: "all 0.15s",
                }}
              >
                <div style={{ ...SANS, fontSize: 12.5, fontWeight: isSelected ? 700 : 600, color: isSelected ? T.actionBase : T.textPrimary, lineHeight: 1.35 }}>
                  {stmt.title}
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginTop: 4 }}>
                  <span style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                    {TYPE_LABELS[stmt.statement_type] || stmt.statement_type}
                  </span>
                  <span style={{ ...MONO, fontSize: 10, color: T.textMuted }}>
                    {stmt.lines.length} rows
                  </span>
                </div>
              </button>
            );
          })}
        </div>
        {onOpenPublishing && (
          <div style={{ padding: 12, borderTop: `1px solid ${T.border}` }}>
            <button
              onClick={onOpenPublishing}
              style={{
                width: "100%",
                ...SANS,
                fontSize: 12,
                fontWeight: 700,
                padding: "9px 12px",
                borderRadius: 7,
                border: "none",
                background: T.navyHeader,
                color: "#fff",
                cursor: "pointer",
              }}
            >
              Publish in Sidewinder →
            </button>
          </div>
        )}
      </div>

      {/* Main Statement Canvas */}
      <div style={{ flex: 1, overflowY: "auto", padding: "20px 24px" }}>
        {activeStmt && (
          <div
            style={{
              maxWidth: 1120,
              margin: "0 auto",
              background: T.cardBg,
              border: `1px solid ${T.border}`,
              borderRadius: 10,
              overflow: "hidden",
              boxShadow: "0 2px 6px rgba(15, 23, 42, 0.04)",
            }}
          >
            {/* Statement Header */}
            <div
              style={{
                padding: "16px 22px",
                borderBottom: `1px solid ${T.border}`,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "flex-start",
                gap: 16,
                background: "#fafbfc",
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
                            ? "#eff6ff"
                            : T.okBg,
                      color:
                        activeStmt.source_type === "excel_binding"
                          ? "#047857"
                          : activeStmt.source_type === "core_fs"
                            ? "#1d4ed8"
                            : T.okBase,
                      border: `1px solid ${
                        activeStmt.source_type === "excel_binding"
                          ? "#a7f3d0"
                          : activeStmt.source_type === "core_fs"
                            ? "#bfdbfe"
                            : T.okBorder
                      }`,
                    }}
                  >
                    {activeStmt.source_type === "excel_binding"
                      ? `EXCEL DIRECT · ${primaryDocument.sec_form || "Workbook"}`
                      : activeStmt.source_type === "core_fs"
                        ? `DOCUMENT UPLOAD · ${primaryDocument.sec_form || "Financials"}`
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
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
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
                    const bg = isSection
                      ? "#f1f5f9"
                      : isTotal
                        ? "#f8fafc"
                        : rIdx % 2 === 1
                          ? "#fcfdfe"
                          : "#ffffff";

                    return (
                      <tr
                        key={ln.id}
                        style={{
                          background: bg,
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
                          {ln.label}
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
    </div>
  );
}
