import React, { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { T, SANS, MONO } from "../../theme/tokens";
import { TEMPLATE_TYPES } from "../../data/financials";
import { TEAM } from "../../data/team";
import { Avatar } from "../primitives/Avatar";
import {
  stpApi,
  type StpFundGroup,
  type StpPropagateResponse,
  type StpReportTemplate,
} from "../../lib/stpApi";
import { ScopeBadge } from "../fundTabs/RealStpTabs";

export function TemplateConfigScreen({
  onClose,
  isRealMode = false,
}: {
  onClose: () => void;
  isRealMode?: boolean;
}) {
  if (isRealMode) {
    return <RealMultiTierTemplateStudio onClose={onClose} />;
  }
  return <PrototypeTemplateModal onClose={onClose} />;
}

function RealMultiTierTemplateStudio({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [selectedGroupId, setSelectedGroupId] = useState<string>("");
  const [editingTpl, setEditingTpl] = useState<StpReportTemplate | null>(null);
  const [unitScale, setUnitScale] = useState<"EXACT" | "THOUSANDS" | "MILLIONS">("THOUSANDS");
  const [decimals, setDecimals] = useState<number>(0);
  const [negFmt, setNegFmt] = useState<"PARENTHESES" | "MINUS" | "RED_PARENTHESES">("PARENTHESES");
  const [soiGrouping, setSoiGrouping] = useState<"ASSET_CLASS" | "SECTOR" | "FAIR_VALUE_LEVEL">("ASSET_CLASS");
  const [primaryColor, setPrimaryColor] = useState<string>("#0f2942");
  const [saving, setSaving] = useState(false);
  const [propagatingId, setPropagatingId] = useState<string | null>(null);
  const [batchResult, setBatchResult] = useState<StpPropagateResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const { data: groups = [], isLoading: groupsLoading } = useQuery<StpFundGroup[]>({
    queryKey: ["stp-fund-groups"],
    queryFn: () => stpApi.listFundGroups(),
  });

  useEffect(() => {
    if (groups.length > 0 && !selectedGroupId) {
      setSelectedGroupId(groups[0].id);
    }
  }, [groups, selectedGroupId]);

  const activeGroup = groups.find((g) => g.id === selectedGroupId) ?? null;

  const {
    data: templates = [],
    isLoading: tplsLoading,
    refetch: refetchTemplates,
  } = useQuery<StpReportTemplate[]>({
    queryKey: ["stp-templates", selectedGroupId],
    enabled: Boolean(selectedGroupId),
    queryFn: () => stpApi.listTemplates(selectedGroupId),
  });

  const startEdit = (tpl: StpReportTemplate) => {
    setEditingTpl(tpl);
    setUnitScale((tpl.formatting_json?.unit_scale as any) || "THOUSANDS");
    setDecimals(Number(tpl.formatting_json?.decimal_places ?? 0));
    setNegFmt((tpl.formatting_json?.negative_format as any) || "PARENTHESES");
    setSoiGrouping((tpl.formatting_json?.soi_grouping as any) || "ASSET_CLASS");
    setPrimaryColor(String(tpl.style_overrides_json?.primary_color || "#0f2942"));
    setErrorMsg(null);
  };

  const handleSaveTemplate = async (andPropagate: boolean) => {
    if (!editingTpl) return;
    setSaving(true);
    setErrorMsg(null);
    setBatchResult(null);
    try {
      await stpApi.updateTemplate(editingTpl.id, {
        formatting_json: {
          unit_scale: unitScale,
          decimal_places: decimals,
          negative_format: negFmt,
          soi_grouping: soiGrouping,
        },
        style_overrides_json: {
          primary_color: primaryColor,
          table_header_bg: primaryColor,
        },
        propagate_to_group: false,
      });
      await refetchTemplates();
      if (andPropagate && activeGroup) {
        const res = await stpApi.propagateTemplate(editingTpl.id, activeGroup.id);
        setBatchResult(res);
      }
      setEditingTpl(null);
      queryClient.invalidateQueries({ queryKey: ["funds"] });
      queryClient.invalidateQueries({ queryKey: ["fund-workspace"] });
      queryClient.invalidateQueries({ queryKey: ["stp-pipeline"] });
      queryClient.invalidateQueries({ queryKey: ["sidewinder-pages"] });
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to save template");
    } finally {
      setSaving(false);
    }
  };

  const handlePropagate = async (tpl: StpReportTemplate) => {
    if (!activeGroup) return;
    setPropagatingId(tpl.id);
    setErrorMsg(null);
    setBatchResult(null);
    try {
      const res = await stpApi.propagateTemplate(tpl.id, activeGroup.id);
      setBatchResult(res);
      queryClient.invalidateQueries({ queryKey: ["funds"] });
      queryClient.invalidateQueries({ queryKey: ["fund-workspace"] });
      queryClient.invalidateQueries({ queryKey: ["stp-pipeline"] });
      queryClient.invalidateQueries({ queryKey: ["sidewinder-pages"] });
    } catch (err: any) {
      setErrorMsg(err?.message || "Propagation failed");
    } finally {
      setPropagatingId(null);
    }
  };

  return (
    <div
      className="modal-overlay"
      role="dialog"
      aria-modal="true"
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15,23,42,0.68)",
        zIndex: 550,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 20,
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: T.cardBg,
          borderRadius: 12,
          width: 1020,
          maxWidth: "96vw",
          height: "86vh",
          display: "flex",
          flexDirection: "column",
          boxShadow: "0 24px 64px rgba(0,0,0,0.3)",
          overflow: "hidden",
        }}
      >
        {/* Header */}
        <div style={{ background: T.navyHeader, padding: "16px 22px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ ...SANS, fontWeight: 700, fontSize: 16, color: "#fff" }}>
              Multi-Tier STP Template & Client Segregation Studio
            </div>
            <div style={{ ...SANS, fontSize: 11.5, color: "#94a3b8", marginTop: 2 }}>
              Global System → Client / Fund Group Templates → Fund Overrides · One-click Straight-Through Processing for 100s of funds
            </div>
          </div>
          <button onClick={onClose} aria-label="Close" style={{ background: "none", border: "none", color: "#cbd5e1", cursor: "pointer", fontSize: 18 }}>
            ✕
          </button>
        </div>

        <div style={{ flex: 1, display: "flex", overflow: "hidden" }}>
          {/* Left Client / Fund Group Segregation Sidebar */}
          <div style={{ width: 290, background: T.appBg, borderRight: `1px solid ${T.border}`, padding: 14, overflowY: "auto" }}>
            <div style={{ ...SANS, fontSize: 10.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: T.textMuted, marginBottom: 10 }}>
              Segregated Client / Fund Groups ({groups.length})
            </div>
            {groupsLoading ? (
              <div style={{ ...SANS, fontSize: 12, color: T.textMuted }}>Loading client groups...</div>
            ) : (
              groups.map((grp) => {
                const active = grp.id === selectedGroupId;
                return (
                  <div
                    key={grp.id}
                    onClick={() => { setSelectedGroupId(grp.id); setEditingTpl(null); setBatchResult(null); }}
                    style={{
                      padding: "11px 12px",
                      borderRadius: 8,
                      border: `1.5px solid ${active ? T.actionBase : T.border}`,
                      background: active ? "#fff" : "#f8fafc",
                      marginBottom: 9,
                      cursor: "pointer",
                    }}
                  >
                    <div style={{ ...SANS, fontSize: 12.5, fontWeight: 700, color: T.textPrimary }}>
                      {grp.client_name}
                    </div>
                    <div style={{ ...SANS, fontSize: 11, color: T.textMuted, marginTop: 2 }}>
                      {grp.group_name}
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 7 }}>
                      <span style={{ ...MONO, fontSize: 9.5, color: "#3730a3", background: "#eef2ff", padding: "2px 6px", borderRadius: 4 }}>
                        🔒 {grp.isolation_namespace}
                      </span>
                      <span style={{ ...MONO, fontSize: 10.5, fontWeight: 700, color: T.textPrimary }}>
                        {grp.fund_count} funds
                      </span>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Right Template List + Editor + Batch Propagation Report */}
          <div style={{ flex: 1, overflowY: "auto", padding: 20 }}>
            {activeGroup && (
              <div style={{ background: "#eef2ff", border: "1px solid #c7d2fe", borderRadius: 8, padding: "10px 14px", marginBottom: 16, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                <div>
                  <div style={{ ...SANS, fontSize: 12, fontWeight: 700, color: "#1e1b4b" }}>
                    Viewing Segregated Workspace: {activeGroup.client_name} ({activeGroup.regime})
                  </div>
                  <div style={{ ...SANS, fontSize: 11, color: "#4338ca" }}>
                    Showing Global System templates + templates strictly scoped to {activeGroup.isolation_namespace}. Other clients&apos; templates are isolated by policy.
                  </div>
                </div>
                <span style={{ ...MONO, fontSize: 11, fontWeight: 700, color: "#3730a3", whiteSpace: "nowrap" }}>
                  {activeGroup.accounting_standard}
                </span>
              </div>
            )}

            {errorMsg && (
              <div style={{ padding: 10, borderRadius: 8, background: T.errorBg, color: T.errorBase, border: `1px solid ${T.errorBorder}`, ...SANS, fontSize: 12, marginBottom: 14 }}>
                ⚠ {errorMsg}
              </div>
            )}

            {batchResult && (
              <div style={{ background: T.okBg, border: `1px solid ${T.okBorder}`, borderRadius: 10, padding: 14, marginBottom: 16 }}>
                <div style={{ ...SANS, fontSize: 13, fontWeight: 700, color: T.okBase, marginBottom: 8 }}>
                  ⚡ STP Batch Propagation Complete — {batchResult.funds_processed} funds recomputed in {batchResult.elapsed_ms} ms ({batchResult.template_name})
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 8 }}>
                  {batchResult.results.map((r) => (
                    <div key={r.fund_id} style={{ background: "#fff", borderRadius: 6, padding: "8px 10px", border: `1px solid ${T.okBorder}` }}>
                      <div style={{ ...SANS, fontSize: 11.5, fontWeight: 700, color: T.textPrimary }}>{r.fund_name}</div>
                      <div style={{ ...MONO, fontSize: 10.5, color: T.textMuted, marginTop: 3 }}>
                        {r.statements_generated} stmts · {r.workpapers_computed} WPs · {r.cross_checks_passed}/{r.cross_checks_total} checks PASS
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {editingTpl && (
              <div style={{ background: "#fffbeb", border: "1.5px solid #fcd34d", borderRadius: 10, padding: 16, marginBottom: 16 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                  <div style={{ ...SANS, fontSize: 13.5, fontWeight: 700, color: "#92400e" }}>
                    Editing Template: {editingTpl.name} (v{editingTpl.version})
                  </div>
                  <ScopeBadge scope={editingTpl.scope_level} />
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 10, marginBottom: 14 }}>
                  <div>
                    <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#78350f", display: "block", marginBottom: 3 }}>Unit Scale</label>
                    <select value={unitScale} onChange={(e) => setUnitScale(e.target.value as any)} style={{ ...SANS, width: "100%", padding: "6px 8px", borderRadius: 5, border: "1px solid #f59e0b", fontSize: 11.5 }}>
                      <option value="EXACT">Exact ($)</option>
                      <option value="THOUSANDS">Thousands ($000s)</option>
                      <option value="MILLIONS">Millions ($M)</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#78350f", display: "block", marginBottom: 3 }}>Decimals</label>
                    <select value={decimals} onChange={(e) => setDecimals(Number(e.target.value))} style={{ ...SANS, width: "100%", padding: "6px 8px", borderRadius: 5, border: "1px solid #f59e0b", fontSize: 11.5 }}>
                      <option value={0}>0</option>
                      <option value={2}>2</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#78350f", display: "block", marginBottom: 3 }}>Negatives</label>
                    <select value={negFmt} onChange={(e) => setNegFmt(e.target.value as any)} style={{ ...SANS, width: "100%", padding: "6px 8px", borderRadius: 5, border: "1px solid #f59e0b", fontSize: 11.5 }}>
                      <option value="PARENTHESES">(1,234)</option>
                      <option value="RED_PARENTHESES">Red (1,234)</option>
                      <option value="MINUS">-1,234</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#78350f", display: "block", marginBottom: 3 }}>SOI Grouping</label>
                    <select value={soiGrouping} onChange={(e) => setSoiGrouping(e.target.value as any)} style={{ ...SANS, width: "100%", padding: "6px 8px", borderRadius: 5, border: "1px solid #f59e0b", fontSize: 11.5 }}>
                      <option value="ASSET_CLASS">Asset Class</option>
                      <option value="SECTOR">Sector</option>
                      <option value="FAIR_VALUE_LEVEL">FV Level</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ ...SANS, fontSize: 10.5, fontWeight: 700, color: "#78350f", display: "block", marginBottom: 3 }}>Brand Color</label>
                    <input type="color" value={primaryColor} onChange={(e) => setPrimaryColor(e.target.value)} style={{ width: "100%", height: 30, border: "none", cursor: "pointer" }} />
                  </div>
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    disabled={saving}
                    onClick={() => handleSaveTemplate(true)}
                    style={{ ...SANS, fontSize: 12, fontWeight: 700, padding: "7px 14px", borderRadius: 6, border: "none", background: "#b45309", color: "#fff", cursor: "pointer" }}
                  >
                    {saving ? "Saving & Propagating..." : `⚡ Save & Propagate STP to ${activeGroup?.fund_count || 0} Funds`}
                  </button>
                  <button
                    disabled={saving}
                    onClick={() => handleSaveTemplate(false)}
                    style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "7px 12px", borderRadius: 6, border: "1px solid #f59e0b", background: "#fff", color: "#92400e", cursor: "pointer" }}
                  >
                    Save Only
                  </button>
                  <button
                    onClick={() => setEditingTpl(null)}
                    style={{ ...SANS, fontSize: 12, padding: "7px 12px", borderRadius: 6, border: `1px solid ${T.border}`, background: "#fff", cursor: "pointer" }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {tplsLoading ? (
              <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted }}>Loading templates...</div>
            ) : (
              templates.map((tpl) => {
                const isGroupDefault = activeGroup?.default_template_id === tpl.id;
                const isProp = propagatingId === tpl.id;
                return (
                  <div
                    key={tpl.id}
                    style={{
                      background: "#fff",
                      border: `1.5px solid ${isGroupDefault ? T.actionBase : T.border}`,
                      borderRadius: 10,
                      padding: 14,
                      marginBottom: 10,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
                      <div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <span style={{ ...SANS, fontSize: 13.5, fontWeight: 700, color: T.textPrimary }}>{tpl.name}</span>
                          <ScopeBadge scope={tpl.scope_level} />
                          <span style={{ ...MONO, fontSize: 10, color: T.textMuted }}>v{tpl.version}</span>
                          {isGroupDefault && (
                            <span style={{ ...SANS, fontSize: 9.5, fontWeight: 700, padding: "2px 6px", borderRadius: 4, background: T.okBg, color: T.okBase }}>
                              ACTIVE GROUP DEFAULT
                            </span>
                          )}
                        </div>
                        {tpl.description && (
                          <div style={{ ...SANS, fontSize: 11.5, color: T.textMuted, marginTop: 4 }}>{tpl.description}</div>
                        )}
                        <div style={{ display: "flex", gap: 10, marginTop: 8, flexWrap: "wrap" }}>
                          <span style={{ ...MONO, fontSize: 10.5, background: T.appBg, padding: "2px 7px", borderRadius: 4 }}>
                            Scale: {tpl.formatting_json?.unit_scale || "Inherited"}
                          </span>
                          <span style={{ ...MONO, fontSize: 10.5, background: T.appBg, padding: "2px 7px", borderRadius: 4 }}>
                            SOI: {tpl.formatting_json?.soi_grouping || "Inherited"}
                          </span>
                          <span style={{ ...MONO, fontSize: 10.5, background: T.appBg, padding: "2px 7px", borderRadius: 4 }}>
                            Negatives: {tpl.formatting_json?.negative_format || "Inherited"}
                          </span>
                        </div>
                      </div>
                      <div style={{ display: "flex", gap: 8, flexShrink: 0 }}>
                        <button
                          onClick={() => startEdit(tpl)}
                          style={{
                            ...SANS,
                            fontSize: 11.5,
                            fontWeight: 600,
                            padding: "6px 12px",
                            borderRadius: 6,
                            border: `1px solid ${T.border}`,
                            background: "#fff",
                            color: T.textPrimary,
                            cursor: "pointer",
                          }}
                        >
                          Edit Settings
                        </button>
                        {activeGroup && (
                          <button
                            disabled={isProp}
                            onClick={() => handlePropagate(tpl)}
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
                            {isProp ? "Running STP..." : `⚡ Run STP (${activeGroup.fund_count} Funds)`}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function PrototypeTemplateModal({ onClose }: { onClose: () => void }) {
  const [templates, setTemplates] = useState(TEMPLATE_TYPES);
  const [uploading, setUploading] = useState<string | null>(null);
  const handleUpload = (key: string) => {
    setUploading(key);
    setTimeout(() => {
      setTemplates((prev) =>
        prev.map((t) => (t.key === key ? { ...t, uploaded: true, uploadedBy: "u1", uploadedAt: "Just now" } : t))
      );
      setUploading(null);
    }, 1200);
  };
  return (
    <div
      className="modal-overlay"
      role="dialog"
      aria-modal="true"
      style={{ position: "fixed", inset: 0, background: "rgba(26,35,50,0.65)", zIndex: 500, display: "flex", alignItems: "center", justifyContent: "center" }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{ background: T.cardBg, borderRadius: 12, width: 640, maxHeight: "85vh", display: "flex", flexDirection: "column", boxShadow: "0 20px 60px rgba(0,0,0,0.25)", overflow: "hidden" }}
      >
        <div style={{ background: T.navyHeader, padding: "16px 22px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ ...SANS, fontWeight: 700, fontSize: 15, color: "#fff" }}>Template Configuration</div>
            <div style={{ ...SANS, fontSize: 11, color: "#8898aa", marginTop: 2 }}>
              Upload custom Word and Excel templates for client deliverables
            </div>
          </div>
          <button onClick={onClose} aria-label="Close" style={{ background: "none", border: "none", color: "#8898aa", cursor: "pointer", fontSize: 18 }}>
            ✕
          </button>
        </div>
        <div style={{ overflowY: "auto", padding: "20px 22px" }}>
          {templates.map((tmpl) => {
            const uploader = tmpl.uploadedBy ? TEAM.find((m) => m.id === tmpl.uploadedBy) : null;
            const isUploading = uploading === tmpl.key;
            return (
              <div key={tmpl.key} style={{ display: "flex", alignItems: "center", gap: 14, padding: "13px 14px", borderRadius: 8, border: `1px solid ${T.border}`, marginBottom: 10 }}>
                <span style={{ fontSize: 24, flexShrink: 0 }}>{tmpl.icon}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ ...SANS, fontWeight: 700, fontSize: 13, marginBottom: 2 }}>{tmpl.label}</div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ ...SANS, fontSize: 10, color: T.textMuted }}>{tmpl.client}</span>
                    <span style={{ ...MONO, fontSize: 10, color: T.textMuted, background: T.appBg, padding: "1px 5px", borderRadius: 3, border: `1px solid ${T.border}` }}>{tmpl.ext}</span>
                    {tmpl.uploaded && uploader && (
                      <span style={{ ...SANS, fontSize: 10, color: T.textMuted, display: "flex", alignItems: "center", gap: 4 }}>
                        <Avatar user={uploader} size={14} />
                        {uploader.name} · {tmpl.uploadedAt}
                      </span>
                    )}
                  </div>
                </div>
                <div style={{ flexShrink: 0 }}>
                  {isUploading ? (
                    <span style={{ ...SANS, fontSize: 12, color: T.actionBase, fontWeight: 600 }}>Uploading…</span>
                  ) : tmpl.uploaded ? (
                    <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                      <span style={{ ...SANS, fontSize: 10, fontWeight: 700, padding: "3px 8px", borderRadius: 4, background: T.okBg, color: T.okBase, border: `1px solid ${T.okBorder}`, display: "flex", alignItems: "center", gap: 3 }}>
                        <span>✓</span>Uploaded
                      </span>
                      <button onClick={() => handleUpload(tmpl.key)} style={{ ...SANS, fontSize: 11, color: T.actionBase, background: "transparent", border: `1px solid ${T.actionBase}`, borderRadius: 5, padding: "4px 10px", cursor: "pointer", fontWeight: 600 }}>
                        Replace
                      </button>
                    </div>
                  ) : (
                    <button onClick={() => handleUpload(tmpl.key)} style={{ ...SANS, fontSize: 12, fontWeight: 600, padding: "7px 14px", borderRadius: 6, border: "none", background: T.actionBase, color: "#fff", cursor: "pointer", display: "flex", alignItems: "center", gap: 6 }}>
                      <span>↑</span>Upload
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
