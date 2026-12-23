import React, { useMemo, useState } from "react";
import { T, MONO, SANS } from "../../theme/tokens";
import {
  ACCOUNTING_STANDARD_OPTIONS,
  BASE_CURRENCY_OPTIONS,
  DOCUMENT_PURPOSE_OPTIONS,
  FUND_STRUCTURE_GROUPS,
  REGIME_OPTIONS,
  getFormatBadgeStyle,
  type DocumentPurpose,
  type EditableBulkFund,
  type RegulatoryRegime,
} from "./onboardingTypes";

type ReviewFilter = "ALL" | "NEEDS_REVIEW" | "HIGH_CONFIDENCE" | "OVERRIDDEN" | "EXCLUDED";

export function BulkStagingGrid({
  rows,
  warnings,
  totalFilesReceived,
  executing,
  onChangeRows,
  onBackToUpload,
  onConfirmExecute,
}: {
  rows: EditableBulkFund[];
  warnings: string[];
  totalFilesReceived: number;
  executing: boolean;
  onChangeRows: React.Dispatch<React.SetStateAction<EditableBulkFund[]>>;
  onBackToUpload: () => void;
  onConfirmExecute: () => void;
}) {
  const [filter, setFilter] = useState<ReviewFilter>("ALL");
  const [search, setSearch] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  // Bulk action bar fields
  const [bulkSponsor, setBulkSponsor] = useState("");
  const [bulkRegime, setBulkRegime] = useState<"" | RegulatoryRegime>("");
  const [bulkStructure, setBulkStructure] = useState("");
  const [bulkMode, setBulkMode] = useState<"" | "FULL" | "SIDEWINDER_STANDALONE">("");
  const [bulkAccounting, setBulkAccounting] = useState("");
  const [bulkCurrency, setBulkCurrency] = useState("");

  const counts = useMemo(() => {
    const included = rows.filter((r) => r.included);
    const needsReview = rows.filter((r) => r.included && r.needs_review && !r.confirmed);
    const highConf = rows.filter((r) => r.included && (!r.needs_review || r.confirmed));
    const overridden = rows.filter((r) => r.overridden);
    const excluded = rows.filter((r) => !r.included);
    return {
      total: rows.length,
      included: included.length,
      needsReview: needsReview.length,
      highConf: highConf.length,
      overridden: overridden.length,
      excluded: excluded.length,
    };
  }, [rows]);

  const visibleRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows.filter((r) => {
      if (filter === "NEEDS_REVIEW" && !(r.included && r.needs_review && !r.confirmed)) return false;
      if (filter === "HIGH_CONFIDENCE" && !(r.included && (!r.needs_review || r.confirmed)))
        return false;
      if (filter === "OVERRIDDEN" && !r.overridden) return false;
      if (filter === "EXCLUDED" && r.included) return false;
      if (!q) return true;
      return (
        r.fund_name.toLowerCase().includes(q) ||
        r.client_name.toLowerCase().includes(q) ||
        r.fund_structure.toLowerCase().includes(q) ||
        r.files.some((f) => f.filename.toLowerCase().includes(q))
      );
    });
  }, [rows, filter, search]);

  const updateRow = (itemId: string, patch: Partial<EditableBulkFund>) => {
    onChangeRows((prev) =>
      prev.map((row) => {
        if (row.item_id !== itemId) return row;
        const next = { ...row, ...patch };
        if (
          next.regulatory_regime !== row.original_regime ||
          next.fund_structure !== row.original_structure
        ) {
          next.overridden = true;
          next.confirmed = true;
        }
        return next;
      })
    );
  };

  const toggleSelectRow = (itemId: string) => {
    setSelectedIds((prev) =>
      prev.includes(itemId) ? prev.filter((id) => id !== itemId) : [...prev, itemId]
    );
  };

  const allVisibleSelected =
    visibleRows.length > 0 && visibleRows.every((r) => selectedIds.includes(r.item_id));

  const toggleSelectAllVisible = () => {
    if (allVisibleSelected) {
      const visibleSet = new Set(visibleRows.map((r) => r.item_id));
      setSelectedIds((prev) => prev.filter((id) => !visibleSet.has(id)));
    } else {
      const merged = new Set([...selectedIds, ...visibleRows.map((r) => r.item_id)]);
      setSelectedIds(Array.from(merged));
    }
  };

  const handleApplyBulkOverrides = () => {
    if (selectedIds.length === 0) return;
    const target = new Set(selectedIds);
    onChangeRows((prev) =>
      prev.map((row) => {
        if (!target.has(row.item_id)) return row;
        const next = { ...row };
        if (bulkSponsor.trim()) next.client_name = bulkSponsor.trim();
        if (bulkRegime) {
          next.regulatory_regime = bulkRegime;
          if (!bulkStructure) {
            const def = REGIME_OPTIONS.find((o) => o.value === bulkRegime)?.defaultStructure;
            if (def) next.fund_structure = def;
          }
        }
        if (bulkStructure) next.fund_structure = bulkStructure;
        if (bulkMode) next.publishing_mode = bulkMode;
        if (bulkAccounting) next.accounting_standard = bulkAccounting;
        if (bulkCurrency) next.base_currency = bulkCurrency;
        if (
          next.regulatory_regime !== row.original_regime ||
          next.fund_structure !== row.original_structure
        ) {
          next.overridden = true;
        }
        next.confirmed = true;
        return next;
      })
    );
    setBulkSponsor("");
    setBulkRegime("");
    setBulkStructure("");
    setBulkMode("");
    setBulkAccounting("");
    setBulkCurrency("");
  };

  const handleBulkInclude = (included: boolean) => {
    if (selectedIds.length === 0) return;
    const target = new Set(selectedIds);
    onChangeRows((prev) => prev.map((r) => (target.has(r.item_id) ? { ...r, included } : r)));
  };

  const handleBulkConfirm = () => {
    const target = selectedIds.length > 0 ? new Set(selectedIds) : null;
    onChangeRows((prev) =>
      prev.map((r) =>
        target === null || target.has(r.item_id) ? { ...r, confirmed: true } : r
      )
    );
  };

  const handleMergeSelected = () => {
    if (selectedIds.length < 2) return;
    const target = new Set(selectedIds);
    const chosen = rows.filter((r) => target.has(r.item_id));
    if (chosen.length < 2) return;
    const primary = chosen[0];
    const mergedFiles = chosen.flatMap((c) => c.files);
    const mergedFormats = Array.from(new Set(mergedFiles.map((f) => f.format_label))).sort();
    const mergedRow: EditableBulkFund = {
      ...primary,
      files: mergedFiles,
      source_formats: mergedFormats,
      estimated_statements: chosen.reduce((acc, c) => acc + c.estimated_statements, 0),
      estimated_notes: chosen.reduce((acc, c) => acc + c.estimated_notes, 0),
      confirmed: true,
      included: true,
    };
    onChangeRows((prev) => {
      const next: EditableBulkFund[] = [];
      let inserted = false;
      for (const r of prev) {
        if (target.has(r.item_id)) {
          if (!inserted) {
            next.push(mergedRow);
            inserted = true;
          }
        } else {
          next.push(r);
        }
      }
      return next;
    });
    setSelectedIds([mergedRow.item_id]);
  };

  const handleSplitRow = (itemId: string) => {
    onChangeRows((prev) => {
      const next: EditableBulkFund[] = [];
      for (const r of prev) {
        if (r.item_id !== itemId || r.files.length < 2) {
          next.push(r);
          continue;
        }
        r.files.forEach((f, idx) => {
          const cleanName = f.filename.replace(/\.[^.]+$/, "").replace(/[_\-]+/g, " ");
          next.push({
            ...r,
            item_id: `${r.item_id}-s${idx + 1}`,
            fund_name: idx === 0 ? r.fund_name : cleanName,
            files: [f],
            source_formats: [f.format_label],
            needs_review: true,
            confirmed: false,
          });
        });
      }
      return next;
    });
  };

  return (
    <div className="fade-in">
      {/* Warnings from ZIP / skipped files */}
      {warnings.length > 0 && (
        <div
          style={{
            background: "#fffbeb",
            border: "1px solid #fcd34d",
            borderRadius: 8,
            padding: "10px 14px",
            marginBottom: 14,
            ...SANS,
            fontSize: 12,
            color: "#92400e",
          }}
        >
          <strong>Intake Notices ({warnings.length}):</strong>{" "}
          {warnings.slice(0, 4).join(" · ")}
          {warnings.length > 4 ? ` (+${warnings.length - 4} more)` : ""}
        </div>
      )}

      {/* Top KPI Summary Strip */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
          gap: 10,
          marginBottom: 16,
        }}
      >
        {[
          {
            label: "Files Scanned",
            value: totalFilesReceived,
            color: T.textPrimary,
            bg: T.cardBg,
            border: T.border,
          },
          {
            label: "Funds Detected",
            value: counts.total,
            color: T.actionBase,
            bg: T.cardBg,
            border: T.border,
          },
          {
            label: "Confirmed / Included",
            value: counts.included,
            color: T.okBase,
            bg: T.okBg,
            border: T.okBorder,
          },
          {
            label: "Needs Review",
            value: counts.needsReview,
            color: counts.needsReview > 0 ? "#b45309" : T.okBase,
            bg: counts.needsReview > 0 ? "#fffbeb" : T.cardBg,
            border: counts.needsReview > 0 ? "#fcd34d" : T.border,
          },
          {
            label: "Overridden",
            value: counts.overridden,
            color: T.actionBase,
            bg: T.cardBg,
            border: T.border,
          },
        ].map((kpi) => (
          <div
            key={kpi.label}
            style={{
              background: kpi.bg,
              border: `1px solid ${kpi.border}`,
              borderRadius: 8,
              padding: "10px 14px",
            }}
          >
            <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: T.textMuted, textTransform: "uppercase" }}>
              {kpi.label}
            </div>
            <div style={{ ...MONO, fontSize: 20, fontWeight: 700, color: kpi.color, marginTop: 2 }}>
              {kpi.value}
            </div>
          </div>
        ))}
      </div>

      {/* Main Staging Card */}
      <div
        style={{
          background: T.cardBg,
          border: `1px solid ${T.border}`,
          borderRadius: 10,
          overflow: "hidden",
        }}
      >
        {/* Filter Pills + Search Header */}
        <div
          style={{
            padding: "12px 16px",
            borderBottom: `1px solid ${T.border}`,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
            background: "#fafbfc",
          }}
        >
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {(
              [
                { id: "ALL", label: `All (${counts.total})` },
                { id: "NEEDS_REVIEW", label: `Needs Review (${counts.needsReview})` },
                { id: "HIGH_CONFIDENCE", label: `Ready / High Conf (${counts.highConf})` },
                { id: "OVERRIDDEN", label: `Overridden (${counts.overridden})` },
                { id: "EXCLUDED", label: `Excluded (${counts.excluded})` },
              ] as { id: ReviewFilter; label: string }[]
            ).map((tab) => {
              const active = filter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFilter(tab.id)}
                  style={{
                    ...SANS,
                    fontSize: 11.5,
                    fontWeight: 700,
                    padding: "5px 11px",
                    borderRadius: 6,
                    border: `1px solid ${active ? T.actionBase : T.border}`,
                    background: active ? T.actionBase : "#fff",
                    color: active ? "#fff" : T.textPrimary,
                    cursor: "pointer",
                  }}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search fund, sponsor, structure, filename..."
              style={{
                ...SANS,
                fontSize: 12,
                padding: "6px 10px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                width: 245,
              }}
            />
            {counts.needsReview > 0 && (
              <button
                type="button"
                onClick={handleBulkConfirm}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 700,
                  padding: "6px 10px",
                  borderRadius: 6,
                  border: `1px solid ${T.okBorder}`,
                  background: T.okBg,
                  color: T.okBase,
                  cursor: "pointer",
                }}
              >
                ✓ Confirm All Auto-Detected
              </button>
            )}
          </div>
        </div>

        {/* Bulk Action Toolbar (active when 1+ rows selected) */}
        {selectedIds.length > 0 && (
          <div
            style={{
              padding: "10px 16px",
              background: T.actionBg,
              borderBottom: `1px solid #bfdbfe`,
              display: "flex",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 8,
            }}
          >
            <span style={{ ...MONO, fontSize: 11, fontWeight: 700, color: T.actionBase }}>
              {selectedIds.length} SELECTED:
            </span>
            <input
              type="text"
              value={bulkSponsor}
              onChange={(e) => setBulkSponsor(e.target.value)}
              placeholder="Set Sponsor / GP..."
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                width: 145,
                background: "#fff",
              }}
            />
            <select
              value={bulkRegime}
              onChange={(e) => setBulkRegime(e.target.value as "" | RegulatoryRegime)}
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
              }}
            >
              <option value="">Set Regime...</option>
              {REGIME_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <select
              value={bulkStructure}
              onChange={(e) => setBulkStructure(e.target.value)}
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
                maxWidth: 185,
              }}
            >
              <option value="">Set Fund Type...</option>
              {FUND_STRUCTURE_GROUPS.map((grp) => (
                <optgroup key={grp.group} label={grp.group}>
                  {grp.options.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
            <select
              value={bulkAccounting}
              onChange={(e) => setBulkAccounting(e.target.value)}
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
              }}
            >
              <option value="">Framework...</option>
              {ACCOUNTING_STANDARD_OPTIONS.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
            <select
              value={bulkCurrency}
              onChange={(e) => setBulkCurrency(e.target.value)}
              style={{
                ...MONO,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
              }}
            >
              <option value="">CCY</option>
              {BASE_CURRENCY_OPTIONS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <select
              value={bulkMode}
              onChange={(e) => setBulkMode(e.target.value as "" | "FULL" | "SIDEWINDER_STANDALONE")}
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 8px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
              }}
            >
              <option value="">Mode...</option>
              <option value="FULL">Full Platform</option>
              <option value="SIDEWINDER_STANDALONE">Sidewinder Standalone</option>
            </select>
            <button
              type="button"
              onClick={handleApplyBulkOverrides}
              style={{
                ...SANS,
                fontSize: 11.5,
                fontWeight: 700,
                padding: "5px 11px",
                borderRadius: 5,
                border: "none",
                background: T.actionBase,
                color: "#fff",
                cursor: "pointer",
              }}
            >
              Apply to {selectedIds.length}
            </button>
            {selectedIds.length >= 2 && (
              <button
                type="button"
                onClick={handleMergeSelected}
                title="Combine files from selected rows into a single Fund"
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 700,
                  padding: "5px 10px",
                  borderRadius: 5,
                  border: `1px solid ${T.actionBase}`,
                  background: "#fff",
                  color: T.actionBase,
                  cursor: "pointer",
                }}
              >
                Merge into 1 Fund
              </button>
            )}
            <button
              type="button"
              onClick={() => handleBulkInclude(true)}
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 600,
                padding: "5px 9px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
                color: T.okBase,
                cursor: "pointer",
              }}
            >
              Include
            </button>
            <button
              type="button"
              onClick={() => handleBulkInclude(false)}
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 600,
                padding: "5px 9px",
                borderRadius: 5,
                border: `1px solid ${T.border}`,
                background: "#fff",
                color: T.errorBase,
                cursor: "pointer",
              }}
            >
              Exclude
            </button>
            <button
              type="button"
              onClick={() => setSelectedIds([])}
              style={{
                ...SANS,
                fontSize: 11,
                fontWeight: 600,
                background: "none",
                border: "none",
                color: T.textMuted,
                cursor: "pointer",
              }}
            >
              Clear
            </button>
          </div>
        )}

        {/* Scrollable 100-Fund Inline-Editable Staging Table */}
        <div style={{ maxHeight: 540, overflowY: "auto", overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
            <thead>
              <tr
                style={{
                  position: "sticky",
                  top: 0,
                  zIndex: 2,
                  background: T.navyHeader,
                  color: "#fff",
                }}
              >
                <th style={{ padding: "9px 10px", width: 36, textAlign: "center" }}>
                  <input
                    type="checkbox"
                    checked={allVisibleSelected}
                    onChange={toggleSelectAllVisible}
                    title="Select all visible rows for bulk edit"
                  />
                </th>
                <th style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", padding: "9px 10px", textAlign: "left", minWidth: 230 }}>
                  Fund Legal Name & Sponsor
                </th>
                <th style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", padding: "9px 10px", textAlign: "left", minWidth: 255 }}>
                  Auto-Detected Regime & Fund Type (Confirm / Overwrite)
                </th>
                <th style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", padding: "9px 10px", textAlign: "left", minWidth: 225 }}>
                  Document · Basis · Currency · Mode
                </th>
                <th style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", padding: "9px 10px", textAlign: "left", minWidth: 200 }}>
                  Source Files & Signals
                </th>
                <th style={{ ...SANS, fontSize: 10, fontWeight: 700, textTransform: "uppercase", padding: "9px 10px", textAlign: "right", width: 92 }}>
                  Action
                </th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row) => {
                const isSelected = selectedIds.includes(row.item_id);
                const confPct = Math.round(row.confidence * 100);
                const statusBadge = row.overridden
                  ? { label: "✎ Overridden", bg: T.actionBg, color: T.actionBase, border: "#bfdbfe" }
                  : row.confirmed || !row.needs_review
                    ? { label: `✓ Auto ${confPct}%`, bg: T.okBg, color: T.okBase, border: T.okBorder }
                    : { label: `⚠ Review ${confPct}%`, bg: "#fffbeb", color: "#b45309", border: "#fcd34d" };

                return (
                  <tr
                    key={row.item_id}
                    style={{
                      borderBottom: `1px solid ${T.border}`,
                      background: !row.included
                        ? "#f1f5f9"
                        : isSelected
                          ? "#f0f9ff"
                          : "#fff",
                      opacity: row.included ? 1 : 0.58,
                      verticalAlign: "top",
                    }}
                  >
                    <td style={{ padding: "10px 10px", textAlign: "center" }}>
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onChange={() => toggleSelectRow(row.item_id)}
                      />
                    </td>

                    {/* Fund Legal Name, Sponsor, Optional Code */}
                    <td style={{ padding: "10px 10px" }}>
                      <input
                        type="text"
                        value={row.fund_name}
                        onChange={(e) => updateRow(row.item_id, { fund_name: e.target.value })}
                        placeholder="Fund Legal Name"
                        style={{
                          ...SANS,
                          width: "100%",
                          fontSize: 12.5,
                          fontWeight: 700,
                          padding: "5px 7px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          color: T.textPrimary,
                          boxSizing: "border-box",
                        }}
                      />
                      <div style={{ display: "flex", gap: 5, marginTop: 5 }}>
                        <input
                          type="text"
                          value={row.client_name}
                          onChange={(e) => updateRow(row.item_id, { client_name: e.target.value })}
                          placeholder="Sponsor / GP"
                          style={{
                            ...SANS,
                            flex: 1,
                            fontSize: 11,
                            padding: "4px 6px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                            color: T.textMuted,
                            boxSizing: "border-box",
                          }}
                        />
                        <input
                          type="text"
                          value={row.fund_code}
                          onChange={(e) => updateRow(row.item_id, { fund_code: e.target.value })}
                          placeholder="Auto Code"
                          title="Optional custom Fund Code (auto-generated if blank)"
                          style={{
                            ...MONO,
                            width: 82,
                            fontSize: 10.5,
                            padding: "4px 6px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                            color: T.textMuted,
                            boxSizing: "border-box",
                          }}
                        />
                      </div>
                    </td>

                    {/* Auto-Detected Regime + Fund Structure + Confidence + Evidence */}
                    <td style={{ padding: "10px 10px" }}>
                      <div style={{ display: "flex", gap: 5, alignItems: "center", marginBottom: 5, flexWrap: "wrap" }}>
                        <span
                          style={{
                            ...MONO,
                            fontSize: 10,
                            fontWeight: 700,
                            padding: "2px 6px",
                            borderRadius: 4,
                            background: statusBadge.bg,
                            color: statusBadge.color,
                            border: `1px solid ${statusBadge.border}`,
                            whiteSpace: "nowrap",
                          }}
                        >
                          {statusBadge.label}
                        </span>
                        {row.stp_ready && (
                          <span
                            title="Raw Trial Balance / Holdings detected — will auto-run Straight-Through Processing into Statements, Workpapers, Cross-Checks & Typst PDF"
                            style={{
                              ...MONO,
                              fontSize: 9.5,
                              fontWeight: 700,
                              padding: "2px 6px",
                              borderRadius: 4,
                              background: "#eef2ff",
                              color: "#3730a3",
                              border: "1px solid #c7d2fe",
                              whiteSpace: "nowrap",
                            }}
                          >
                            ⚡ Live STP
                            {row.has_trial_balance && row.has_holdings
                              ? " (TB + Holdings)"
                              : row.has_trial_balance
                                ? " (TB)"
                                : " (Holdings)"}
                          </span>
                        )}
                        {row.needs_review && !row.confirmed && row.included && (
                          <button
                            type="button"
                            onClick={() => updateRow(row.item_id, { confirmed: true })}
                            style={{
                              ...SANS,
                              fontSize: 10,
                              fontWeight: 700,
                              padding: "2px 6px",
                              borderRadius: 4,
                              border: `1px solid ${T.okBorder}`,
                              background: "#fff",
                              color: T.okBase,
                              cursor: "pointer",
                            }}
                          >
                            Confirm
                          </button>
                        )}
                      </div>
                      <select
                        value={row.regulatory_regime}
                        onChange={(e) => {
                          const reg = e.target.value as RegulatoryRegime;
                          const def =
                            REGIME_OPTIONS.find((o) => o.value === reg)?.defaultStructure ??
                            row.fund_structure;
                          updateRow(row.item_id, {
                            regulatory_regime: reg,
                            fund_structure: def,
                          });
                        }}
                        style={{
                          ...SANS,
                          width: "100%",
                          fontSize: 11.5,
                          fontWeight: 600,
                          padding: "4px 6px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          marginBottom: 5,
                        }}
                      >
                        {REGIME_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                      <select
                        value={row.fund_structure}
                        onChange={(e) =>
                          updateRow(row.item_id, { fund_structure: e.target.value })
                        }
                        style={{
                          ...SANS,
                          width: "100%",
                          fontSize: 11.5,
                          padding: "4px 6px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                        }}
                      >
                        {FUND_STRUCTURE_GROUPS.map((grp) => (
                          <optgroup key={grp.group} label={grp.group}>
                            {grp.options.map((opt) => (
                              <option key={opt} value={opt}>
                                {opt}
                              </option>
                            ))}
                          </optgroup>
                        ))}
                      </select>
                      {row.evidence.length > 0 && (
                        <div
                          style={{
                            ...SANS,
                            fontSize: 10.5,
                            color: T.textMuted,
                            marginTop: 4,
                            lineHeight: 1.35,
                          }}
                        >
                          {row.evidence.slice(0, 2).join(" · ")}
                        </div>
                      )}
                    </td>

                    {/* Document Purpose, Accounting Standard, Currency, Period End, Mode */}
                    <td style={{ padding: "10px 10px" }}>
                      <select
                        value={row.document_purpose}
                        onChange={(e) =>
                          updateRow(row.item_id, {
                            document_purpose: e.target.value as DocumentPurpose,
                          })
                        }
                        style={{
                          ...SANS,
                          width: "100%",
                          fontSize: 11,
                          padding: "4px 6px",
                          borderRadius: 4,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          marginBottom: 5,
                        }}
                      >
                        {DOCUMENT_PURPOSE_OPTIONS.map((p) => (
                          <option key={p.value} value={p.value}>
                            {p.label}
                          </option>
                        ))}
                      </select>
                      <div style={{ display: "flex", gap: 4, marginBottom: 5 }}>
                        <select
                          value={row.accounting_standard}
                          onChange={(e) =>
                            updateRow(row.item_id, { accounting_standard: e.target.value })
                          }
                          style={{
                            ...SANS,
                            flex: 1,
                            fontSize: 10.5,
                            padding: "4px 5px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                            background: "#fff",
                          }}
                        >
                          {ACCOUNTING_STANDARD_OPTIONS.map((std) => (
                            <option key={std} value={std}>
                              {std}
                            </option>
                          ))}
                        </select>
                        <select
                          value={row.base_currency}
                          onChange={(e) =>
                            updateRow(row.item_id, { base_currency: e.target.value })
                          }
                          style={{
                            ...MONO,
                            width: 60,
                            fontSize: 10.5,
                            padding: "4px 4px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                            background: "#fff",
                          }}
                        >
                          {BASE_CURRENCY_OPTIONS.map((ccy) => (
                            <option key={ccy} value={ccy}>
                              {ccy}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div style={{ display: "flex", gap: 4 }}>
                        <input
                          type="date"
                          value={row.report_date || "2025-12-31"}
                          onChange={(e) =>
                            updateRow(row.item_id, { report_date: e.target.value })
                          }
                          style={{
                            ...MONO,
                            width: 112,
                            fontSize: 10.5,
                            padding: "3px 5px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                          }}
                        />
                        <select
                          value={row.publishing_mode}
                          onChange={(e) =>
                            updateRow(row.item_id, {
                              publishing_mode: e.target.value as "FULL" | "SIDEWINDER_STANDALONE",
                            })
                          }
                          style={{
                            ...SANS,
                            flex: 1,
                            fontSize: 10.5,
                            padding: "3px 5px",
                            borderRadius: 4,
                            border: `1px solid ${T.border}`,
                            background: "#fff",
                          }}
                        >
                          <option value="FULL">Full Platform</option>
                          <option value="SIDEWINDER_STANDALONE">Sidewinder Only</option>
                        </select>
                      </div>
                    </td>

                    {/* Source Files + Pairing / Split metadata */}
                    <td style={{ padding: "10px 10px" }}>
                      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        {row.files.map((f, idx) => {
                          const badge = getFormatBadgeStyle(f.format_label);
                          return (
                            <div
                              key={`${f.file_id}-${idx}`}
                              style={{ display: "flex", alignItems: "center", gap: 5 }}
                            >
                              <span
                                style={{
                                  ...MONO,
                                  fontSize: 9,
                                  fontWeight: 700,
                                  padding: "1px 5px",
                                  borderRadius: 3,
                                  background: badge.bg,
                                  color: badge.color,
                                  border: `1px solid ${badge.border}`,
                                  flexShrink: 0,
                                }}
                              >
                                {badge.label}
                              </span>
                              <span
                                title={f.filename}
                                style={{
                                  ...SANS,
                                  fontSize: 11,
                                  color: T.textPrimary,
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  whiteSpace: "nowrap",
                                  maxWidth: 155,
                                }}
                              >
                                {f.filename}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                      {row.files.some((f) => f.sheet_names?.length) && (
                        <div style={{ ...MONO, fontSize: 9.5, color: T.actionBase, marginTop: 4 }}>
                          Split tabs: {row.files.flatMap((f) => f.sheet_names || []).join(", ")}
                        </div>
                      )}
                      {row.files.some((f) => f.page_range?.length === 2) && (
                        <div style={{ ...MONO, fontSize: 9.5, color: T.actionBase, marginTop: 4 }}>
                          Split pages:{" "}
                          {row.files
                            .filter((f) => f.page_range?.length === 2)
                            .map((f) => `p.${f.page_range![0]}–${f.page_range![1]}`)
                            .join(", ")}
                        </div>
                      )}
                      <div style={{ ...MONO, fontSize: 10, color: T.textMuted, marginTop: 4 }}>
                        ~{row.estimated_statements} stmts · ~{row.estimated_notes} notes
                      </div>
                      {row.files.length >= 2 && (
                        <button
                          type="button"
                          onClick={() => handleSplitRow(row.item_id)}
                          style={{
                            ...SANS,
                            fontSize: 10,
                            fontWeight: 600,
                            color: T.actionBase,
                            background: "none",
                            border: "none",
                            padding: 0,
                            marginTop: 3,
                            cursor: "pointer",
                          }}
                        >
                          Split into separate funds
                        </button>
                      )}
                    </td>

                    {/* Include / Exclude toggle */}
                    <td style={{ padding: "10px 10px", textAlign: "right" }}>
                      <button
                        type="button"
                        onClick={() => updateRow(row.item_id, { included: !row.included })}
                        style={{
                          ...SANS,
                          fontSize: 11,
                          fontWeight: 600,
                          padding: "4px 9px",
                          borderRadius: 5,
                          border: `1px solid ${T.border}`,
                          background: "#fff",
                          color: row.included ? T.errorBase : T.okBase,
                          cursor: "pointer",
                        }}
                      >
                        {row.included ? "Exclude" : "Include"}
                      </button>
                    </td>
                  </tr>
                );
              })}
              {visibleRows.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
                    style={{
                      padding: 32,
                      textAlign: "center",
                      color: T.textMuted,
                      ...SANS,
                    }}
                  >
                    No detected funds match this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Bottom Confirmation Footer */}
        <div
          style={{
            padding: "14px 18px",
            borderTop: `1px solid ${T.border}`,
            background: "#fafbfc",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={onBackToUpload}
              disabled={executing}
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
              ← Back to Files
            </button>
            <div style={{ ...SANS, fontSize: 12, color: T.textPrimary }}>
              <strong>{counts.included}</strong> of <strong>{counts.total}</strong>{" "}
              {counts.total === 1 ? "fund" : "funds"} ready to onboard
              {counts.needsReview > 0 && (
                <span style={{ color: "#b45309", marginLeft: 8, fontWeight: 600 }}>
                  · {counts.needsReview} flagged for review
                </span>
              )}
            </div>
          </div>

          <button
            type="button"
            disabled={executing || counts.included === 0}
            onClick={onConfirmExecute}
            className="glow-btn"
            style={{
              ...SANS,
              fontSize: 13,
              fontWeight: 700,
              padding: "10px 22px",
              borderRadius: 7,
              border: "none",
              background:
                executing || counts.included === 0 ? T.textMuted : T.actionBase,
              color: "#fff",
              cursor: executing || counts.included === 0 ? "not-allowed" : "pointer",
            }}
          >
            {executing
              ? "Starting Batch Onboarding Job..."
              : `Confirm & Onboard ${counts.included} ${counts.included === 1 ? "Fund" : "Funds"} →`}
          </button>
        </div>
      </div>
    </div>
  );
}
