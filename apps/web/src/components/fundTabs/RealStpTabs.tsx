import React, { useState, useEffect, useMemo } from "react";
import { T, MONO, SANS } from "../../theme/tokens";
import {
  stpApi,
  type StpFormattingConfig,
  type StpMappingRule,
  type StpPipelineResponse,
  type StpRunFundSummary,
  type StpWorkpaperRule,
} from "../../lib/stpApi";

export function ScopeBadge({ scope }: { scope?: string }) {
  const s = (scope || "SYSTEM").toUpperCase();
  const style =
    s === "FUND_OVERRIDE"
      ? { bg: "#fef3c7", color: "#92400e", bd: "#fde68a", label: "Fund Override" }
      : s === "CLIENT_GROUP"
        ? { bg: "#e0e7ff", color: "#3730a3", bd: "#c7d2fe", label: "Client Group" }
        : { bg: "#f1f5f9", color: "#475569", bd: "#cbd5e1", label: "Global System" };
  return (
    <span
      style={{
        ...SANS,
        fontSize: 9.5,
        fontWeight: 700,
        padding: "2px 6px",
        borderRadius: 4,
        background: style.bg,
        color: style.color,
        border: `1px solid ${style.bd}`,
        whiteSpace: "nowrap",
        letterSpacing: "0.02em",
      }}
    >
      {style.label}
    </span>
  );
}

function fmtMoneyRaw(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  if (Number.isNaN(n)) return String(val);
  if (n === 0) return "—";
  const abs = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return n < 0 ? `(${abs})` : abs;
}

// ---------------------------------------------------------------------------
// 1. REAL DATA EXPLORER TAB (Raw TB + Holdings + Inline CoA Mapping + Upload)
// ---------------------------------------------------------------------------

export function RealDataExplorerView({
  fundId,
  pipeline,
  loading,
  onPipelineMutated,
  onOpenSettings,
  onJumpToTab,
}: {
  fundId: string;
  pipeline: StpPipelineResponse | null;
  loading: boolean;
  onPipelineMutated: () => void;
  onOpenSettings: () => void;
  onJumpToTab: (tab: string) => void;
}) {
  const [subTab, setSubTab] = useState<"tb" | "holdings" | "upload">("tb");
  const [search, setSearch] = useState("");
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [ruleDraft, setRuleDraft] = useState<Partial<StpMappingRule>>({});
  const [savingRule, setSavingRule] = useState(false);
  const [uploadFeedType, setUploadFeedType] = useState<"TRIAL_BALANCE" | "HOLDINGS">("TRIAL_BALANCE");
  const [uploadSource, setUploadSource] = useState("Advent Geneva GL");
  const [uploading, setUploading] = useState(false);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const tbRows = pipeline?.trial_balance ?? [];
  const holdings = pipeline?.holdings ?? [];
  const rulesById = useMemo(() => {
    const map: Record<string, StpMappingRule> = {};
    for (const r of pipeline?.mapping_rules ?? []) map[r.id] = r;
    return map;
  }, [pipeline]);

  const filteredTb = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return tbRows;
    return tbRows.filter(
      (r) =>
        r.account_code.toLowerCase().includes(q) ||
        r.account_name.toLowerCase().includes(q) ||
        (r.mapped_line_label || "").toLowerCase().includes(q) ||
        (r.mapped_statement || "").toLowerCase().includes(q)
    );
  }, [tbRows, search]);

  const filteredHoldings = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return holdings;
    return holdings.filter(
      (h) =>
        h.security_name.toLowerCase().includes(q) ||
        (h.ticker || "").toLowerCase().includes(q) ||
        h.asset_class.toLowerCase().includes(q) ||
        h.sector.toLowerCase().includes(q)
    );
  }, [holdings, search]);

  const handleStartEditRule = (ruleId: string) => {
    const existing = rulesById[ruleId];
    if (!existing) return;
    setEditingRuleId(ruleId);
    setRuleDraft({ ...existing });
  };

  const handleSaveRule = async () => {
    if (!editingRuleId || !ruleDraft.id) return;
    setSavingRule(true);
    setBanner(null);
    try {
      await stpApi.updateFundSettings(fundId, {
        target_scope: "FUND_OVERRIDE",
        mapping_rules_json: [ruleDraft as StpMappingRule],
      });
      setEditingRuleId(null);
      setBanner({
        kind: "ok",
        text: `Updated CoA mapping rule '${ruleDraft.line_label}' and recomputed Financial Statements, Workpapers & Sidewinder Typst PDF.`,
      });
      onPipelineMutated();
    } catch (err: any) {
      setBanner({ kind: "err", text: err?.message || "Failed to update mapping rule" });
    } finally {
      setSavingRule(false);
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setBanner(null);
    try {
      const res = await stpApi.ingestRawFeed(fundId, file, uploadFeedType, uploadSource);
      setBanner({
        kind: "ok",
        text: `Ingested ${file.name} (${uploadFeedType}) and auto-computed ${res.statements_generated} statements & ${res.workpapers_computed} workpapers (${res.cross_checks_passed}/${res.cross_checks_total} cross-checks passed).`,
      });
      onPipelineMutated();
      setSubTab(uploadFeedType === "TRIAL_BALANCE" ? "tb" : "holdings");
    } catch (err: any) {
      setBanner({ kind: "err", text: err?.message || "Upload failed" });
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleDownloadSampleCsv = () => {
    const csv =
      "account_code,account_name,account_category,debit,credit,ending_balance,prior_balance\n" +
      "1110,Senior Secured Loans at Fair Value,Asset,125000000,0,125000000,112000000\n" +
      "1010,Cash and Money Market Sweep,Asset,8500000,0,8500000,7200000\n" +
      "1210,Accrued Interest Receivable,Asset,1850000,0,1850000,1600000\n" +
      "2010,Revolving Credit Facility Payable,Liability,0,22000000,-22000000,-19500000\n" +
      "2110,Management Fee Payable,Liability,0,480000,-480000,-420000\n" +
      "3010,Beginning Partners Capital,Capital,0,104500000,-104500000,-95000000\n" +
      "3110,LP Capital Contributions,Capital,0,5000000,-5000000,-3500000\n" +
      "3210,LP Distributions,Capital,6200000,0,6200000,5100000\n" +
      "4010,Loan Interest Income,Income,0,12400000,-12400000,-10900000\n" +
      "5010,Management Fee Expense,Expense,1720000,0,1720000,1520000\n" +
      "5210,Admin Audit and Legal Fees,Expense,460000,0,460000,410000\n" +
      "6110,Net Unrealized Appreciation,Gains,0,1250000,-1250000,-2910000\n";
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${pipeline?.fund_code || "fund"}_sample_trial_balance.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", ...SANS, color: T.textMuted }}>
        Loading raw Trial Balance, Holdings & CoA mapping lineage from PostgreSQL...
      </div>
    );
  }

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden", background: T.appBg }}>
      {/* Top Pipeline Ribbon */}
      <div
        style={{
          background: T.cardBg,
          borderBottom: `1px solid ${T.border}`,
          padding: "10px 20px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {(["tb", "holdings", "upload"] as const).map((k) => {
            const label =
              k === "tb"
                ? `Trial Balance GL (${tbRows.length})`
                : k === "holdings"
                  ? `Portfolio Holdings (${holdings.length})`
                  : "↑ Upload Raw CSV / Excel";
            const active = subTab === k;
            return (
              <button
                key={k}
                onClick={() => setSubTab(k)}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: active ? 700 : 600,
                  padding: "6px 12px",
                  borderRadius: 6,
                  border: `1px solid ${active ? T.actionBase : T.border}`,
                  background: active ? T.actionBg : "#fff",
                  color: active ? T.actionBase : T.textMuted,
                  cursor: "pointer",
                }}
              >
                {label}
              </button>
            );
          })}
          {pipeline?.fund_group && (
            <span
              style={{
                ...MONO,
                fontSize: 10.5,
                padding: "3px 8px",
                borderRadius: 5,
                background: "#eef2ff",
                color: "#3730a3",
                border: "1px solid #c7d2fe",
              }}
              title="Strict Client / Fund Group Isolation Boundary"
            >
              🔒 {pipeline.fund_group.client_name} · {pipeline.fund_group.isolation_namespace}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {subTab !== "upload" && (
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search accounts, mappings, securities..."
              style={{
                ...SANS,
                fontSize: 11.5,
                padding: "5px 10px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                width: 220,
              }}
            />
          )}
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
            }}
          >
            ⚙ Template & Formatting
          </button>
          <button
            onClick={() => onJumpToTab("statements")}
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
            }}
          >
            View Statements →
          </button>
        </div>
      </div>

      {banner && (
        <div
          style={{
            padding: "9px 20px",
            background: banner.kind === "ok" ? T.okBg : T.errorBg,
            color: banner.kind === "ok" ? T.okBase : T.errorBase,
            borderBottom: `1px solid ${banner.kind === "ok" ? T.okBorder : T.errorBorder}`,
            ...SANS,
            fontSize: 12,
            fontWeight: 600,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span>{banner.text}</span>
          <div style={{ display: "flex", gap: 10 }}>
            {banner.kind === "ok" && (
              <button
                onClick={() => onJumpToTab("publishing")}
                style={{
                  ...SANS,
                  fontSize: 11,
                  fontWeight: 700,
                  padding: "3px 10px",
                  borderRadius: 4,
                  border: `1px solid ${T.okBorder}`,
                  background: "#fff",
                  color: T.okBase,
                  cursor: "pointer",
                }}
              >
                Open Updated Sidewinder PDF →
              </button>
            )}
            <button
              onClick={() => setBanner(null)}
              style={{ background: "none", border: "none", cursor: "pointer", color: "inherit" }}
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {/* Inline CoA Rule Edit Modal Strip */}
      {editingRuleId && ruleDraft && (
        <div
          style={{
            background: "#fffbeb",
            borderBottom: "1px solid #fde68a",
            padding: "12px 20px",
            display: "flex",
            alignItems: "flex-end",
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <div>
            <div style={{ ...SANS, fontSize: 10, fontWeight: 700, color: "#92400e", marginBottom: 3 }}>
              RULE ID / PATTERN
            </div>
            <div style={{ ...MONO, fontSize: 11.5, color: T.textPrimary, padding: "5px 8px", background: "#fff", borderRadius: 5, border: "1px solid #fcd34d" }}>
              {ruleDraft.id} ({ruleDraft.match_type}: {ruleDraft.account_pattern})
            </div>
          </div>
          <div>
            <div style={{ ...SANS, fontSize: 10, fontWeight: 700, color: "#92400e", marginBottom: 3 }}>
              TARGET STATEMENT LINE LABEL (FLOWS DIRECTLY INTO STATEMENTS & TYPST PDF)
            </div>
            <input
              value={ruleDraft.line_label || ""}
              onChange={(e) => setRuleDraft((d) => ({ ...d, line_label: e.target.value }))}
              style={{ ...SANS, fontSize: 12, padding: "5px 10px", borderRadius: 5, border: "1px solid #f59e0b", width: 320 }}
            />
          </div>
          <div>
            <div style={{ ...SANS, fontSize: 10, fontWeight: 700, color: "#92400e", marginBottom: 3 }}>
              SIGN CONVENTION
            </div>
            <select
              value={ruleDraft.sign_convention || "AS_IS"}
              onChange={(e) => setRuleDraft((d) => ({ ...d, sign_convention: e.target.value as any }))}
              style={{ ...SANS, fontSize: 12, padding: "5px 8px", borderRadius: 5, border: "1px solid #f59e0b" }}
            >
              <option value="AS_IS">AS_IS (Debit +)</option>
              <option value="NEGATE">NEGATE (Credit +)</option>
              <option value="ABS">ABS</option>
            </select>
          </div>
          <button
            disabled={savingRule}
            onClick={handleSaveRule}
            style={{
              ...SANS,
              fontSize: 11.5,
              fontWeight: 700,
              padding: "6px 14px",
              borderRadius: 6,
              border: "none",
              background: "#b45309",
              color: "#fff",
              cursor: "pointer",
            }}
          >
            {savingRule ? "Recomputing..." : "Save Rule & Recompute STP"}
          </button>
          <button
            onClick={() => setEditingRuleId(null)}
            style={{
              ...SANS,
              fontSize: 11.5,
              padding: "6px 10px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              background: "#fff",
              cursor: "pointer",
            }}
          >
            Cancel
          </button>
        </div>
      )}

      {/* Body Content */}
      <div style={{ flex: 1, overflow: "auto", padding: 20 }}>
        {subTab === "upload" ? (
          <div style={{ maxWidth: 680, margin: "0 auto", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 24 }}>
            <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
              Ingest Raw Trial Balance or Holdings Feed (Straight-Through Processing)
            </div>
            <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 18 }}>
              Upload a CSV or Excel (`.xlsx`) feed for <strong>{pipeline?.fund_name}</strong>. Rows are persisted immutably in PostgreSQL `raw.*`, automatically mapped using template <strong>{pipeline?.effective_template_name}</strong>, calculated into workpapers & monikers, and compiled into Sidewinder.
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 16 }}>
              <div>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                  Feed Type
                </label>
                <select
                  value={uploadFeedType}
                  onChange={(e) => setUploadFeedType(e.target.value as any)}
                  style={{ ...SANS, width: "100%", padding: "8px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
                >
                  <option value="TRIAL_BALANCE">Trial Balance (General Ledger)</option>
                  <option value="HOLDINGS">Portfolio Holdings (Schedule of Investments)</option>
                </select>
              </div>
              <div>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                  Source Accounting System
                </label>
                <input
                  value={uploadSource}
                  onChange={(e) => setUploadSource(e.target.value)}
                  style={{ ...SANS, width: "100%", padding: "8px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
                />
              </div>
            </div>
            <div style={{ border: `2px dashed ${T.border}`, borderRadius: 10, padding: 28, textAlign: "center", background: T.appBg }}>
              <input
                type="file"
                accept=".csv,.xlsx,.xlsm"
                onChange={handleFileUpload}
                disabled={uploading}
                style={{ ...SANS, fontSize: 12.5 }}
              />
              <div style={{ ...SANS, fontSize: 11.5, color: T.textMuted, marginTop: 10 }}>
                {uploading ? "Ingesting into raw.* and running deterministic STP..." : "Accepts .csv or .xlsx with columns: account_code, account_name, debit, credit, ending_balance"}
              </div>
            </div>
            <div style={{ marginTop: 14, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <button
                onClick={handleDownloadSampleCsv}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 600,
                  padding: "6px 12px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  background: "#fff",
                  color: T.actionBase,
                  cursor: "pointer",
                }}
              >
                ↓ Download Sample Balanced TB CSV
              </button>
              <span style={{ ...MONO, fontSize: 11, color: T.textMuted }}>
                {pipeline?.batches.length ?? 0} batch(es) recorded in raw.ingestion_batches
              </span>
            </div>
          </div>
        ) : subTab === "tb" ? (
          tbRows.length === 0 ? (
            <div style={{ maxWidth: 520, margin: "40px auto", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28, textAlign: "center" }}>
              <div style={{ fontSize: 28, marginBottom: 8 }}>📊</div>
              <div style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
                No Raw Trial Balance Attached Yet
              </div>
              <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 16 }}>
                This fund was onboarded from a filing or document. Upload a CSV or Excel Trial Balance to connect live raw-to-statement Straight-Through Processing!
              </div>
              <button
                onClick={() => setSubTab("upload")}
                style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "8px 16px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
              >
                ↑ Upload Trial Balance CSV / Excel
              </button>
            </div>
          ) : (
            <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <thead>
                  <tr style={{ background: T.navyHeader, color: "#fff" }}>
                    {["Acct", "Account Description", "Category", "Ending Balance ($)", "Prior Period ($)", "Mapped Statement Line (Live Rule)", "Action"].map((h, i) => (
                      <th
                        key={h}
                        style={{
                          ...SANS,
                          fontSize: 10.5,
                          fontWeight: 700,
                          textAlign: i === 3 || i === 4 ? "right" : "left",
                          padding: "9px 12px",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredTb.map((row, idx) => (
                    <tr
                      key={row.id}
                      style={{
                        background: idx % 2 === 1 ? "#f8fafc" : "#fff",
                        borderBottom: `1px solid ${T.border}`,
                      }}
                    >
                      <td style={{ ...MONO, fontSize: 11.5, fontWeight: 700, padding: "8px 12px", color: T.actionBase }}>
                        {row.account_code}
                      </td>
                      <td style={{ ...SANS, fontSize: 12, color: T.textPrimary, padding: "8px 12px" }}>
                        {row.account_name}
                      </td>
                      <td style={{ ...SANS, fontSize: 11, color: T.textMuted, padding: "8px 12px" }}>
                        {row.account_category}
                      </td>
                      <td style={{ ...MONO, fontSize: 11.5, textAlign: "right", padding: "8px 12px", fontWeight: 600 }}>
                        {fmtMoneyRaw(row.ending_balance)}
                      </td>
                      <td style={{ ...MONO, fontSize: 11.5, textAlign: "right", padding: "8px 12px", color: T.textMuted }}>
                        {fmtMoneyRaw(row.prior_balance)}
                      </td>
                      <td style={{ padding: "8px 12px" }}>
                        {row.is_mapped ? (
                          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                            <span
                              style={{
                                ...MONO,
                                fontSize: 10,
                                fontWeight: 700,
                                padding: "2px 6px",
                                borderRadius: 4,
                                background: T.okBg,
                                color: T.okBase,
                                border: `1px solid ${T.okBorder}`,
                              }}
                            >
                              {row.mapped_statement}
                            </span>
                            <span style={{ ...SANS, fontSize: 11.5, color: T.textPrimary }}>
                              {row.mapped_line_label}
                            </span>
                            <ScopeBadge
                              scope={pipeline?.inheritance_map?.[`mapping.${row.mapped_rule_id}`]}
                            />
                          </div>
                        ) : (
                          <span style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.errorBase }}>
                            ⚠ Unmapped Account
                          </span>
                        )}
                      </td>
                      <td style={{ padding: "8px 12px" }}>
                        {row.mapped_rule_id && (
                          <button
                            onClick={() => handleStartEditRule(row.mapped_rule_id!)}
                            style={{
                              ...SANS,
                              fontSize: 11,
                              fontWeight: 600,
                              padding: "3px 9px",
                              borderRadius: 5,
                              border: `1px solid ${T.border}`,
                              background: "#fff",
                              color: T.actionBase,
                              cursor: "pointer",
                            }}
                          >
                            Edit Mapping
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : (
          <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <thead>
                <tr style={{ background: T.navyHeader, color: "#fff" }}>
                  {["Security ID", "Security / Issuer", "Asset Class", "Sector", "FV Level", "Cost Basis ($)", "Fair Value ($)"].map((h, i) => (
                    <th
                      key={h}
                      style={{
                        ...SANS,
                        fontSize: 10.5,
                        fontWeight: 700,
                        textAlign: i >= 5 ? "right" : "left",
                        padding: "9px 12px",
                      }}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filteredHoldings.map((h, idx) => (
                  <tr key={h.id} style={{ background: idx % 2 === 1 ? "#f8fafc" : "#fff", borderBottom: `1px solid ${T.border}` }}>
                    <td style={{ ...MONO, fontSize: 11, padding: "8px 12px", color: T.textMuted }}>{h.security_id}</td>
                    <td style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "8px 12px", color: T.textPrimary }}>{h.security_name}</td>
                    <td style={{ ...SANS, fontSize: 11.5, padding: "8px 12px" }}>{h.asset_class}</td>
                    <td style={{ ...SANS, fontSize: 11.5, padding: "8px 12px", color: T.textMuted }}>{h.sector}</td>
                    <td style={{ padding: "8px 12px" }}>
                      <span
                        style={{
                          ...MONO,
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "2px 6px",
                          borderRadius: 4,
                          background: h.fair_value_level.includes("3") ? "#fef3c7" : "#ecfdf5",
                          color: h.fair_value_level.includes("3") ? "#92400e" : "#065f46",
                        }}
                      >
                        {h.fair_value_level}
                      </span>
                    </td>
                    <td style={{ ...MONO, fontSize: 11.5, textAlign: "right", padding: "8px 12px" }}>{fmtMoneyRaw(h.cost_basis)}</td>
                    <td style={{ ...MONO, fontSize: 11.5, textAlign: "right", padding: "8px 12px", fontWeight: 700 }}>{fmtMoneyRaw(h.market_value)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 2. REAL WORKPAPERS TAB (Live Decimal Engine + Moniker Bindings + Overrides)
// ---------------------------------------------------------------------------

export function RealWorkpapersView({
  fundId,
  pipeline,
  loading,
  onPipelineMutated,
  onJumpToTab,
}: {
  fundId: string;
  pipeline: StpPipelineResponse | null;
  loading: boolean;
  onPipelineMutated: () => void;
  onJumpToTab: (tab: string) => void;
}) {
  const workpapers = pipeline?.workpapers ?? [];
  const [selectedKey, setSelectedKey] = useState<string>(workpapers[0]?.workpaper_key ?? "");
  const [paramDrafts, setParamDrafts] = useState<Record<string, string>>({});
  const [overrideVal, setOverrideVal] = useState<string>("");
  const [overrideReason, setOverrideReason] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (workpapers.length > 0 && !workpapers.some((w) => w.workpaper_key === selectedKey)) {
      setSelectedKey(workpapers[0].workpaper_key);
    }
  }, [workpapers, selectedKey]);

  const activeWp = workpapers.find((w) => w.workpaper_key === selectedKey) ?? workpapers[0] ?? null;
  const activeRule: StpWorkpaperRule | undefined = (pipeline?.workpaper_rules ?? []).find(
    (r) => r.key === activeWp?.workpaper_key
  );

  useEffect(() => {
    if (!activeWp) return;
    const p: Record<string, string> = {};
    for (const [k, v] of Object.entries(activeRule?.parameters || activeWp.lineage?.parameters || {})) {
      p[k] = String(v);
    }
    setParamDrafts(p);
    setOverrideVal(activeWp.is_overridden && activeWp.override_value ? activeWp.override_value : "");
    setOverrideReason(activeWp.override_reason || "");
    setMsg(null);
  }, [activeWp?.workpaper_key, activeWp?.formatted_value]);

  const handleSaveWorkpaper = async (clearOverride = false) => {
    if (!activeWp || !activeRule) return;
    setSaving(true);
    setMsg(null);
    try {
      const updatedParams: Record<string, number | string> = {};
      for (const [k, v] of Object.entries(paramDrafts)) {
        const num = Number(v);
        updatedParams[k] = Number.isNaN(num) ? v : num;
      }
      const nextRule: StpWorkpaperRule = {
        ...activeRule,
        parameters: updatedParams,
        manual_override_value: clearOverride ? null : overrideVal.trim() !== "" ? overrideVal.trim() : null,
        override_reason: clearOverride ? null : overrideReason.trim() || null,
      };
      await stpApi.updateFundSettings(fundId, {
        target_scope: "FUND_OVERRIDE",
        workpaper_rules_json: [nextRule],
      });
      setMsg(
        `Saved workpaper '${activeWp.name}' -> {{${activeWp.var_key}}} updated in Footnotes & Sidewinder Typst PDF!`
      );
      onPipelineMutated();
    } catch (err: any) {
      setMsg(`Error: ${err?.message || "Save failed"}`);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", ...SANS, color: T.textMuted }}>
        Loading STP workpapers & moniker bindings...
      </div>
    );
  }

  if (workpapers.length === 0) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
        <div style={{ maxWidth: 460, textAlign: "center", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28 }}>
          <div style={{ fontSize: 28, marginBottom: 8 }}>🧮</div>
          <div style={{ ...SANS, fontSize: 15, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
            No STP Workpapers Computed Yet
          </div>
          <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted, marginBottom: 16 }}>
            Ingest a Trial Balance in Data Explorer to activate deterministic Decimal workpapers bound to live Footnote monikers.
          </div>
          <button
            onClick={() => onJumpToTab("explorer")}
            style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "8px 16px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer" }}
          >
            Open Data Explorer →
          </button>
        </div>
      </div>
    );
  }

  return (
    <div style={{ flex: 1, display: "flex", overflow: "hidden", background: T.appBg }}>
      {/* Left Workpaper List */}
      <div style={{ width: 320, background: T.cardBg, borderRight: `1px solid ${T.border}`, overflowY: "auto", padding: 14 }}>
        <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: T.textMuted, marginBottom: 10 }}>
          Live STP Workpapers ({workpapers.length})
        </div>
        {workpapers.map((wp) => {
          const active = wp.workpaper_key === activeWp?.workpaper_key;
          return (
            <div
              key={wp.id}
              onClick={() => setSelectedKey(wp.workpaper_key)}
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                border: `1px solid ${active ? T.actionBase : T.border}`,
                background: active ? T.actionBg : "#fff",
                marginBottom: 8,
                cursor: "pointer",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                <span style={{ ...SANS, fontSize: 12, fontWeight: 700, color: T.textPrimary }}>{wp.name}</span>
                {wp.is_overridden && (
                  <span style={{ ...SANS, fontSize: 9, fontWeight: 700, padding: "1px 5px", borderRadius: 4, background: "#fef3c7", color: "#92400e" }}>
                    OVERRIDE
                  </span>
                )}
              </div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 6 }}>
                <span style={{ ...MONO, fontSize: 10.5, color: T.aiBase, background: T.aiBg, padding: "2px 6px", borderRadius: 4 }}>
                  {`{{${wp.var_key}}}`}
                </span>
                <span style={{ ...MONO, fontSize: 13, fontWeight: 700, color: T.navyHeader }}>
                  {wp.formatted_value}
                </span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Right Workpaper Detail & Live Editor */}
      {activeWp && (
        <div style={{ flex: 1, overflowY: "auto", padding: 24 }}>
          <div style={{ maxWidth: 820, margin: "0 auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, marginBottom: 16 }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                  <h2 style={{ ...SANS, fontSize: 19, fontWeight: 700, margin: 0, color: T.textPrimary }}>
                    {activeWp.name}
                  </h2>
                  <ScopeBadge scope={activeWp.lineage?.inheritance} />
                </div>
                <div style={{ ...SANS, fontSize: 12, color: T.textMuted }}>
                  Category: {activeWp.category} · Bound Moniker:{" "}
                  <code style={{ ...MONO, color: T.aiBase, fontWeight: 700 }}>{`{{${activeWp.var_key}}}`}</code>
                </div>
              </div>
              <div style={{ textAlign: "right", background: T.navyHeader, color: "#fff", padding: "10px 16px", borderRadius: 8 }}>
                <div style={{ ...SANS, fontSize: 10, color: "#94a3b8", textTransform: "uppercase" }}>
                  Live Published Value
                </div>
                <div style={{ ...MONO, fontSize: 22, fontWeight: 700 }}>{activeWp.formatted_value}</div>
              </div>
            </div>

            {msg && (
              <div
                style={{
                  padding: "10px 14px",
                  borderRadius: 8,
                  marginBottom: 16,
                  background: msg.startsWith("Error") ? T.errorBg : T.okBg,
                  color: msg.startsWith("Error") ? T.errorBase : T.okBase,
                  border: `1px solid ${msg.startsWith("Error") ? T.errorBorder : T.okBorder}`,
                  ...SANS,
                  fontSize: 12,
                  fontWeight: 600,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                }}
              >
                <span>{msg}</span>
                {!msg.startsWith("Error") && (
                  <button
                    onClick={() => onJumpToTab("footnotes")}
                    style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "4px 10px", borderRadius: 5, border: `1px solid ${T.okBorder}`, background: "#fff", color: T.okBase, cursor: "pointer" }}
                  >
                    See Live Moniker in Footnotes →
                  </button>
                )}
              </div>
            )}

            {/* Formula & Input Lineage Card */}
            <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, padding: 18, marginBottom: 16 }}>
              <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", marginBottom: 8 }}>
                Deterministic Exact-Decimal Formula & Raw Inputs Lineage
              </div>
              <div style={{ ...MONO, fontSize: 13, background: "#0f172a", color: "#93c5fd", padding: "12px 14px", borderRadius: 8, marginBottom: 14 }}>
                {activeWp.formula}
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 10 }}>
                {Object.entries(activeWp.lineage?.referenced_vars || {}).map(([varName, val]) => (
                  <div key={varName} style={{ padding: "8px 10px", borderRadius: 6, background: T.appBg, border: `1px solid ${T.border}` }}>
                    <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>{varName}</div>
                    <div style={{ ...MONO, fontSize: 12.5, fontWeight: 700, color: T.textPrimary, marginTop: 2 }}>
                      {fmtMoneyRaw(val)}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Editable Parameters & Override Card */}
            <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, padding: 18 }}>
              <div style={{ ...SANS, fontSize: 12.5, fontWeight: 700, color: T.textPrimary, marginBottom: 12 }}>
                Edit Workpaper Parameters or Apply Audited Fund Override
              </div>

              {Object.keys(paramDrafts).length > 0 && (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
                  {Object.entries(paramDrafts).map(([pk, pv]) => (
                    <div key={pk}>
                      <label style={{ ...MONO, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                        {pk}
                      </label>
                      <input
                        value={pv}
                        onChange={(e) => setParamDrafts((prev) => ({ ...prev, [pk]: e.target.value }))}
                        style={{ ...MONO, width: "100%", padding: "7px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
                      />
                    </div>
                  ))}
                </div>
              )}

              <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 12, marginBottom: 16 }}>
                <div>
                  <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                    Manual Override Value (optional)
                  </label>
                  <input
                    value={overrideVal}
                    onChange={(e) => setOverrideVal(e.target.value)}
                    placeholder="Leave blank to use formula"
                    style={{ ...MONO, width: "100%", padding: "7px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
                  />
                </div>
                <div>
                  <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                    Audit Justification
                  </label>
                  <input
                    value={overrideReason}
                    onChange={(e) => setOverrideReason(e.target.value)}
                    placeholder="e.g., Adjusted per LPA Side Letter §4.2"
                    style={{ ...SANS, width: "100%", padding: "7px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
                  />
                </div>
              </div>

              <div style={{ display: "flex", gap: 10 }}>
                <button
                  disabled={saving}
                  onClick={() => handleSaveWorkpaper(false)}
                  style={{
                    ...SANS,
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "8px 16px",
                    borderRadius: 6,
                    border: "none",
                    background: T.actionBase,
                    color: "#fff",
                    cursor: "pointer",
                  }}
                >
                  {saving ? "Recomputing..." : "Save & Propagate to Footnotes & PDF"}
                </button>
                {activeWp.is_overridden && (
                  <button
                    disabled={saving}
                    onClick={() => handleSaveWorkpaper(true)}
                    style={{
                      ...SANS,
                      fontSize: 12,
                      fontWeight: 600,
                      padding: "8px 14px",
                      borderRadius: 6,
                      border: `1px solid ${T.border}`,
                      background: "#fff",
                      color: T.textMuted,
                      cursor: "pointer",
                    }}
                  >
                    Clear Override & Revert to Formula
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 3. REAL CROSS-CHECKS TAB (Live 7-Rule Institutional Tie-Out Scorecard)
// ---------------------------------------------------------------------------

export function RealCrossChecksView({
  fundId,
  pipeline,
  loading,
  onPipelineMutated,
}: {
  fundId: string;
  pipeline: StpPipelineResponse | null;
  loading: boolean;
  onPipelineMutated: () => void;
}) {
  const [running, setRunning] = useState(false);
  const checks = pipeline?.cross_checks ?? [];
  const passed = checks.filter((c) => c.status === "PASS").length;

  const handleRerun = async () => {
    setRunning(true);
    try {
      await stpApi.recomputeFund(fundId);
      onPipelineMutated();
    } finally {
      setRunning(false);
    }
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", ...SANS, color: T.textMuted }}>
        Loading institutional cross-statement tie-outs...
      </div>
    );
  }

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: 24, background: T.appBg }}>
      <div style={{ maxWidth: 980, margin: "0 auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <div>
            <h2 style={{ ...SANS, fontSize: 18, fontWeight: 700, margin: 0, color: T.textPrimary }}>
              Automated Cross-Statement Tie-Outs & Footing Verification
            </h2>
            <div style={{ ...SANS, fontSize: 12, color: T.textMuted, marginTop: 3 }}>
              Recomputed deterministically on every raw feed ingest and template setting change.
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span
              style={{
                ...MONO,
                fontSize: 12,
                fontWeight: 700,
                padding: "5px 12px",
                borderRadius: 6,
                background: passed === checks.length && checks.length > 0 ? T.okBg : T.warnBg,
                color: passed === checks.length && checks.length > 0 ? T.okBase : T.warnBase,
                border: `1px solid ${passed === checks.length && checks.length > 0 ? T.okBorder : T.warnBorder}`,
              }}
            >
              {passed} / {checks.length} PASSED
            </span>
            <button
              disabled={running}
              onClick={handleRerun}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 700,
                padding: "7px 14px",
                borderRadius: 6,
                border: "none",
                background: T.actionBase,
                color: "#fff",
                cursor: "pointer",
              }}
            >
              {running ? "Running..." : "↻ Re-Run All Tie-Outs"}
            </button>
          </div>
        </div>

        <div style={{ background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr style={{ background: T.navyHeader, color: "#fff" }}>
                {["Status", "Tie-Out Rule", "Left-Hand Side", "Right-Hand Side", "Variance"].map((h, i) => (
                  <th key={h} style={{ ...SANS, fontSize: 10.5, fontWeight: 700, padding: "10px 12px", textAlign: i >= 2 ? "right" : "left" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {checks.map((cc, idx) => (
                <tr key={cc.id} style={{ background: idx % 2 === 1 ? "#f8fafc" : "#fff", borderBottom: `1px solid ${T.border}` }}>
                  <td style={{ padding: "10px 12px" }}>
                    <span
                      style={{
                        ...MONO,
                        fontSize: 10.5,
                        fontWeight: 700,
                        padding: "3px 8px",
                        borderRadius: 4,
                        background: cc.status === "PASS" ? T.okBg : cc.status === "WARN" ? T.warnBg : T.errorBg,
                        color: cc.status === "PASS" ? T.okBase : cc.status === "WARN" ? T.warnBase : T.errorBase,
                      }}
                    >
                      {cc.status === "PASS" ? "✓ PASS" : cc.status}
                    </span>
                  </td>
                  <td style={{ padding: "10px 12px" }}>
                    <div style={{ ...SANS, fontSize: 12.5, fontWeight: 700, color: T.textPrimary }}>{cc.title}</div>
                    <div style={{ ...MONO, fontSize: 10, color: T.textMuted }}>{cc.rule_code} · {cc.category}</div>
                  </td>
                  <td style={{ padding: "10px 12px", textAlign: "right" }}>
                    <div style={{ ...MONO, fontSize: 12, fontWeight: 600 }}>{fmtMoneyRaw(cc.lhs_value)}</div>
                    <div style={{ ...SANS, fontSize: 10, color: T.textMuted }}>{cc.lhs_label}</div>
                  </td>
                  <td style={{ padding: "10px 12px", textAlign: "right" }}>
                    <div style={{ ...MONO, fontSize: 12, fontWeight: 600 }}>{fmtMoneyRaw(cc.rhs_value)}</div>
                    <div style={{ ...SANS, fontSize: 10, color: T.textMuted }}>{cc.rhs_label}</div>
                  </td>
                  <td style={{ padding: "10px 12px", textAlign: "right", ...MONO, fontSize: 12, fontWeight: 700, color: Number(cc.variance) === 0 ? T.okBase : T.errorBase }}>
                    {fmtMoneyRaw(cc.variance)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 4. LIVE TEMPLATE & STP SETTINGS DRAWER (Settings -> Statements -> PDF!)
// ---------------------------------------------------------------------------

export function RealStpSettingsDrawer({
  fundId,
  pipeline,
  onClose,
  onApplied,
  onJumpToTab,
}: {
  fundId: string;
  pipeline: StpPipelineResponse;
  onClose: () => void;
  onApplied: (summary: StpRunFundSummary) => void;
  onJumpToTab: (tab: string) => void;
}) {
  const [targetScope, setTargetScope] = useState<"FUND_OVERRIDE" | "CLIENT_GROUP">("FUND_OVERRIDE");
  const [propagateToGroup, setPropagateToGroup] = useState(true);
  const [fmt, setFmt] = useState<StpFormattingConfig>(() => ({
    ...pipeline.formatting,
    section_labels: { ...(pipeline.formatting.section_labels || {}) },
  }));
  const [primaryColor, setPrimaryColor] = useState<string>(
    String(pipeline.style_overrides?.primary_color || "#0f2942")
  );
  const [accentColor, setAccentColor] = useState<string>(
    String(pipeline.style_overrides?.accent_color || "#4f46e5")
  );
  const [saving, setSaving] = useState(false);
  const [resultMsg, setResultMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const hasFundOverride = pipeline.template_chain.some((c) => c.scope_level === "FUND_OVERRIDE");

  const handleApply = async () => {
    setSaving(true);
    setErrorMsg(null);
    setResultMsg(null);
    try {
      const summary = await stpApi.updateFundSettings(fundId, {
        target_scope: targetScope,
        formatting_json: fmt,
        style_overrides_json: {
          primary_color: primaryColor,
          accent_color: accentColor,
          table_header_bg: primaryColor,
        },
        propagate_to_group: targetScope === "CLIENT_GROUP" && propagateToGroup,
      });
      setResultMsg(
        targetScope === "CLIENT_GROUP" && propagateToGroup && pipeline.fund_group
          ? `Updated Client Group template & propagated STP across all ${pipeline.fund_group.fund_count} funds in ${pipeline.fund_group.group_name}! Statements, Footnotes & Typst PDF updated.`
          : `Saved Fund Override (v${summary.template_version}) & recomputed ${summary.statements_generated} statements, ${summary.workpapers_computed} workpapers & Sidewinder Typst PDF!`
      );
      onApplied(summary);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to apply template settings");
    } finally {
      setSaving(false);
    }
  };

  const handleResetOverride = async () => {
    setSaving(true);
    setErrorMsg(null);
    try {
      const summary = await stpApi.updateFundSettings(fundId, { reset_fund_override: true });
      setResultMsg("Reset Fund Override — now inheriting cleanly from Client Group template.");
      onApplied(summary);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to reset override");
    } finally {
      setSaving(false);
    }
  };

  const inh = pipeline.inheritance_map || {};

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15, 23, 42, 0.5)",
        zIndex: 600,
        display: "flex",
        justifyContent: "flex-end",
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: 520,
          maxWidth: "95vw",
          height: "100%",
          background: T.cardBg,
          display: "flex",
          flexDirection: "column",
          boxShadow: "-8px 0 32px rgba(0,0,0,0.22)",
        }}
      >
        {/* Header */}
        <div style={{ background: T.navyHeader, color: "#fff", padding: "16px 20px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ ...SANS, fontSize: 15, fontWeight: 700 }}>
              Live Template & STP Formatting Settings
            </div>
            <div style={{ ...SANS, fontSize: 11, color: "#94a3b8", marginTop: 2 }}>
              Changes flow straight through to Financial Statements, Footnote Monikers & Typst PDF
            </div>
          </div>
          <button onClick={onClose} style={{ background: "none", border: "none", color: "#cbd5e1", fontSize: 18, cursor: "pointer" }}>
            ✕
          </button>
        </div>

        {/* Body */}
        <div style={{ flex: 1, overflowY: "auto", padding: "16px 20px" }}>
          {/* Inheritance Chain Visualization */}
          <div style={{ background: T.appBg, border: `1px solid ${T.border}`, borderRadius: 8, padding: 12, marginBottom: 16 }}>
            <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", marginBottom: 8 }}>
              Active Multi-Tier Template Inheritance Chain
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              {pipeline.template_chain.map((step, i) => (
                <React.Fragment key={step.id}>
                  {i > 0 && <span style={{ color: T.textMuted, fontWeight: 700 }}>→</span>}
                  <div style={{ display: "flex", alignItems: "center", gap: 5, background: "#fff", padding: "4px 8px", borderRadius: 6, border: `1px solid ${T.border}` }}>
                    <ScopeBadge scope={step.scope_level} />
                    <span style={{ ...SANS, fontSize: 11, fontWeight: 600, color: T.textPrimary }}>
                      {step.name} (v{step.version})
                    </span>
                  </div>
                </React.Fragment>
              ))}
            </div>
          </div>

          {/* Save Target Scope */}
          {pipeline.fund_group && (
            <div style={{ background: "#eef2ff", border: "1px solid #c7d2fe", borderRadius: 8, padding: 12, marginBottom: 16 }}>
              <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: "#3730a3", marginBottom: 6 }}>
                Where should your changes be saved?
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  onClick={() => setTargetScope("FUND_OVERRIDE")}
                  style={{
                    ...SANS,
                    flex: 1,
                    fontSize: 11.5,
                    fontWeight: 700,
                    padding: "7px 10px",
                    borderRadius: 6,
                    border: `1.5px solid ${targetScope === "FUND_OVERRIDE" ? "#4f46e5" : "#c7d2fe"}`,
                    background: targetScope === "FUND_OVERRIDE" ? "#fff" : "transparent",
                    color: "#1e1b4b",
                    cursor: "pointer",
                  }}
                >
                  This Fund Only (Override)
                </button>
                <button
                  onClick={() => setTargetScope("CLIENT_GROUP")}
                  style={{
                    ...SANS,
                    flex: 1,
                    fontSize: 11.5,
                    fontWeight: 700,
                    padding: "7px 10px",
                    borderRadius: 6,
                    border: `1.5px solid ${targetScope === "CLIENT_GROUP" ? "#4f46e5" : "#c7d2fe"}`,
                    background: targetScope === "CLIENT_GROUP" ? "#fff" : "transparent",
                    color: "#1e1b4b",
                    cursor: "pointer",
                  }}
                >
                  Client Group ({pipeline.fund_group.fund_count} Funds)
                </button>
              </div>
              {targetScope === "CLIENT_GROUP" && (
                <label style={{ ...SANS, fontSize: 11, color: "#3730a3", display: "flex", alignItems: "center", gap: 6, marginTop: 8, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={propagateToGroup}
                    onChange={(e) => setPropagateToGroup(e.target.checked)}
                  />
                  ⚡ Immediately propagate STP recompute across all {pipeline.fund_group.fund_count} funds in {pipeline.fund_group.group_name}
                </label>
              )}
            </div>
          )}

          {resultMsg && (
            <div style={{ padding: 12, borderRadius: 8, background: T.okBg, color: T.okBase, border: `1px solid ${T.okBorder}`, ...SANS, fontSize: 12, fontWeight: 600, marginBottom: 14 }}>
              <div>✓ {resultMsg}</div>
              <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                <button
                  onClick={() => { onJumpToTab("statements"); onClose(); }}
                  style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "4px 10px", borderRadius: 5, border: `1px solid ${T.okBorder}`, background: "#fff", color: T.okBase, cursor: "pointer" }}
                >
                  View Financial Statements
                </button>
                <button
                  onClick={() => { onJumpToTab("publishing"); onClose(); }}
                  style={{ ...SANS, fontSize: 11, fontWeight: 700, padding: "4px 10px", borderRadius: 5, border: "none", background: T.okBase, color: "#fff", cursor: "pointer" }}
                >
                  View Recompiled Typst PDF →
                </button>
              </div>
            </div>
          )}

          {errorMsg && (
            <div style={{ padding: 10, borderRadius: 8, background: T.errorBg, color: T.errorBase, border: `1px solid ${T.errorBorder}`, ...SANS, fontSize: 12, marginBottom: 14 }}>
              ⚠ {errorMsg}
            </div>
          )}

          {/* Numeric Scale & Rounding */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>Unit Scale</label>
                <ScopeBadge scope={inh["formatting.unit_scale"]} />
              </div>
              <select
                value={fmt.unit_scale}
                onChange={(e) => setFmt((f) => ({ ...f, unit_scale: e.target.value as any }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value="EXACT">Exact Dollars ($)</option>
                <option value="THOUSANDS">Thousands ($ in 000s)</option>
                <option value="MILLIONS">Millions ($ in millions)</option>
              </select>
            </div>

            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>Decimal Places</label>
                <ScopeBadge scope={inh["formatting.decimal_places"]} />
              </div>
              <select
                value={fmt.decimal_places}
                onChange={(e) => setFmt((f) => ({ ...f, decimal_places: Number(e.target.value) }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value={0}>0 decimals (whole units)</option>
                <option value={2}>2 decimals (e.g. 412.80)</option>
              </select>
            </div>

            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>Rounding / Footing</label>
                <ScopeBadge scope={inh["formatting.rounding_method"]} />
              </div>
              <select
                value={fmt.rounding_method}
                onChange={(e) => setFmt((f) => ({ ...f, rounding_method: e.target.value as any }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value="LARGEST_REMAINDER">Largest Remainder (Auto-Foot)</option>
                <option value="HALF_UP">Standard Half-Up</option>
              </select>
            </div>

            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>Negative Format</label>
                <ScopeBadge scope={inh["formatting.negative_format"]} />
              </div>
              <select
                value={fmt.negative_format}
                onChange={(e) => setFmt((f) => ({ ...f, negative_format: e.target.value as any }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value="PARENTHESES">Parentheses: (1,234)</option>
                <option value="RED_PARENTHESES">Red Parentheses (Typst PDF)</option>
                <option value="MINUS">Minus Sign: -1,234</option>
              </select>
            </div>

            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>SOI Grouping</label>
                <ScopeBadge scope={inh["formatting.soi_grouping"]} />
              </div>
              <select
                value={fmt.soi_grouping}
                onChange={(e) => setFmt((f) => ({ ...f, soi_grouping: e.target.value as any }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value="ASSET_CLASS">By Asset Class</option>
                <option value="SECTOR">By Industry Sector</option>
                <option value="FAIR_VALUE_LEVEL">By ASC 820 Fair Value Level</option>
              </select>
            </div>

            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>Currency Symbols</label>
                <ScopeBadge scope={inh["formatting.currency_symbol_mode"]} />
              </div>
              <select
                value={fmt.currency_symbol_mode}
                onChange={(e) => setFmt((f) => ({ ...f, currency_symbol_mode: e.target.value as any }))}
                style={{ ...SANS, width: "100%", padding: "7px 9px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12 }}
              >
                <option value="FIRST_AND_TOTAL">First & Total Rows Only</option>
                <option value="EVERY_ROW">Every Row</option>
                <option value="NONE">Header Only (None)</option>
              </select>
            </div>
          </div>

          {/* Toggles */}
          <div style={{ display: "flex", gap: 16, marginBottom: 14, flexWrap: "wrap" }}>
            <label style={{ ...SANS, fontSize: 12, color: T.textPrimary, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={fmt.include_prior_period}
                onChange={(e) => setFmt((f) => ({ ...f, include_prior_period: e.target.checked }))}
              />
              Show Comparative Prior Period Column
            </label>
            <label style={{ ...SANS, fontSize: 12, color: T.textPrimary, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={fmt.show_zero_rows}
                onChange={(e) => setFmt((f) => ({ ...f, show_zero_rows: e.target.checked }))}
              />
              Show Zero-Balance Rows
            </label>
          </div>

          {/* Custom Section Labels */}
          <div style={{ marginBottom: 14 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted }}>
                Capital / Net Assets Terminology (e.g. &quot;Net Assets&quot; vs &quot;Partners&apos; Capital&quot;)
              </label>
              <ScopeBadge scope={inh["formatting.section_labels.NET_ASSETS_LABEL"]} />
            </div>
            <input
              value={fmt.section_labels?.NET_ASSETS_LABEL || "Net Assets"}
              onChange={(e) =>
                setFmt((f) => ({
                  ...f,
                  section_labels: { ...(f.section_labels || {}), NET_ASSETS_LABEL: e.target.value },
                }))
              }
              style={{ ...SANS, width: "100%", padding: "7px 10px", borderRadius: 6, border: `1px solid ${T.border}`, fontSize: 12.5 }}
            />
          </div>

          {/* Typst Document Brand Colors */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 16 }}>
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                Typst Header / Primary Color
              </label>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <input
                  type="color"
                  value={primaryColor}
                  onChange={(e) => setPrimaryColor(e.target.value)}
                  style={{ width: 36, height: 32, border: "none", cursor: "pointer" }}
                />
                <span style={{ ...MONO, fontSize: 12 }}>{primaryColor}</span>
              </div>
            </div>
            <div>
              <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 4 }}>
                Typst Accent Rule Color
              </label>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <input
                  type="color"
                  value={accentColor}
                  onChange={(e) => setAccentColor(e.target.value)}
                  style={{ width: 36, height: 32, border: "none", cursor: "pointer" }}
                />
                <span style={{ ...MONO, fontSize: 12 }}>{accentColor}</span>
              </div>
            </div>
          </div>
        </div>

        {/* Footer Actions */}
        <div style={{ borderTop: `1px solid ${T.border}`, padding: "14px 20px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
          {hasFundOverride ? (
            <button
              disabled={saving}
              onClick={handleResetOverride}
              style={{
                ...SANS,
                fontSize: 11.5,
                fontWeight: 600,
                padding: "7px 12px",
                borderRadius: 6,
                border: `1px solid ${T.border}`,
                background: "#fff",
                color: T.textMuted,
                cursor: "pointer",
              }}
            >
              Reset Fund Override
            </button>
          ) : (
            <span style={{ ...SANS, fontSize: 11, color: T.textMuted }}>
              Inheriting from {pipeline.effective_template_name}
            </span>
          )}
          <button
            disabled={saving}
            onClick={handleApply}
            style={{
              ...SANS,
              fontSize: 12.5,
              fontWeight: 700,
              padding: "9px 18px",
              borderRadius: 6,
              border: "none",
              background: T.actionBase,
              color: "#fff",
              cursor: "pointer",
            }}
          >
            {saving
              ? "Recomputing STP & Typst..."
              : targetScope === "CLIENT_GROUP"
                ? "⚡ Save & Propagate to Group"
                : "Save & Recompute Document"}
          </button>
        </div>
      </div>
    </div>
  );
}
