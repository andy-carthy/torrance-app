import React, { useState, useMemo, useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { T, MONO, SANS } from "../../theme/tokens";
import { apiClient } from "../../lib/api";
import type { FundSeed } from "../../types";
import type { ApiDocumentWorkspaceResponse } from "../../lib/fundMapper";

export function RealFootnoteEditorView({
  fund,
  primaryDocument,
  loading,
  onOpenPublishing,
}: {
  fund: FundSeed;
  primaryDocument: ApiDocumentWorkspaceResponse | null;
  loading: boolean;
  onOpenPublishing?: () => void;
}) {
  const qc = useQueryClient();
  const notes = primaryDocument?.notes ?? [];
  const monikerValues = primaryDocument?.moniker_values ?? {};

  const [activeId, setActiveId] = useState<string | null>(notes[0]?.id ?? null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [previewMode, setPreviewMode] = useState(true);
  const [search, setSearch] = useState("");
  const [saving, setSaving] = useState(false);
  const [savedBanner, setSavedBanner] = useState<string | null>(null);

  useEffect(() => {
    if (notes.length > 0 && !notes.some((n) => n.id === activeId)) {
      setActiveId(notes[0].id);
    }
  }, [notes, activeId]);

  const activeNote = useMemo(() => notes.find((n) => n.id === activeId) ?? notes[0] ?? null, [notes, activeId]);

  useEffect(() => {
    if (activeNote) {
      setDraftTitle(activeNote.title);
      setDraftBody(activeNote.body_template);
    }
  }, [activeNote?.id, activeNote?.updated_at]);

  const filteredNotes = useMemo(() => {
    const q = search.trim().toLowerCase();
    const sorted = [...notes].sort((a, b) => a.display_order - b.display_order);
    return q
      ? sorted.filter(
          (n) =>
            n.title.toLowerCase().includes(q) ||
            n.category.toLowerCase().includes(q) ||
            n.body_template.toLowerCase().includes(q)
        )
      : sorted;
  }, [notes, search]);

  const isDirty = activeNote ? draftTitle !== activeNote.title || draftBody !== activeNote.body_template : false;

  const handleSave = async () => {
    if (!activeNote) return;
    setSaving(true);
    try {
      await apiClient.PATCH("/api/v1/sidewinder/notes/{note_id}", {
        params: { path: { note_id: activeNote.id } },
        body: { title: draftTitle, body_template: draftBody },
      });
      await qc.invalidateQueries({ queryKey: ["fund-workspace", fund.dbId] });
      if (primaryDocument?.id) {
        await qc.invalidateQueries({ queryKey: ["sidewinder-doc", primaryDocument.id] });
        await qc.invalidateQueries({ queryKey: ["sidewinder-pages", primaryDocument.id] });
      }
      setSavedBanner("Saved & synced");
      setTimeout(() => setSavedBanner(null), 3000);
    } finally {
      setSaving(false);
    }
  };

  const insertMoniker = (key: string) => {
    if (previewMode) setPreviewMode(false);
    setDraftBody((prev) => `${prev}${prev.endsWith(" ") || !prev ? "" : " "}{{${key}}}`);
  };

  const renderResolvedBody = (template: string) => {
    const parts = template.split(/(\{\{[A-Z0-9_]+\}\})/g);
    return parts.map((part, i) => {
      const m = part.match(/^\{\{([A-Z0-9_]+)\}\}$/);
      if (m) {
        const key = m[1];
        const val = monikerValues[key];
        return (
          <span
            key={i}
            title={`Dynamic Moniker: {{${key}}}`}
            style={{
              background: val ? T.aiBg : T.warnBg,
              color: val ? T.aiBase : T.warnBase,
              border: `1px solid ${val ? T.aiBorder : T.warnBorder}`,
              borderRadius: 4,
              padding: "1px 5px",
              fontWeight: 600,
              fontSize: 12.5,
            }}
          >
            {val ?? part}
          </span>
        );
      }
      return <React.Fragment key={i}>{part}</React.Fragment>;
    });
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", color: T.textMuted, ...SANS }}>
        Loading structured Notes Library from PostgreSQL...
      </div>
    );
  }

  if (!primaryDocument || notes.length === 0) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", padding: 32, background: T.appBg }}>
        <div style={{ maxWidth: 460, textAlign: "center", background: T.cardBg, border: `1px solid ${T.border}`, borderRadius: 12, padding: 28 }}>
          <div style={{ fontSize: 32, marginBottom: 10 }}>📝</div>
          <div style={{ ...SANS, fontSize: 16, fontWeight: 700, color: T.textPrimary, marginBottom: 6 }}>
            No Footnotes Harvested Yet
          </div>
          <div style={{ ...SANS, fontSize: 12.5, color: T.textMuted }}>
            Onboard this fund from SEC EDGAR to populate structured Notes and dynamic monikers.
          </div>
        </div>
      </div>
    );
  }

  const monikerEntries = Object.entries(monikerValues);

  return (
    <div style={{ display: "flex", flex: 1, overflow: "hidden", background: T.appBg }}>
      {/* Left Notes Navigator (strict sequential GAAP order) */}
      <div
        style={{
          width: 280,
          background: T.cardBg,
          borderRight: `1px solid ${T.border}`,
          display: "flex",
          flexDirection: "column",
          flexShrink: 0,
        }}
      >
        <div style={{ padding: "12px 14px", borderBottom: `1px solid ${T.border}` }}>
          <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, textTransform: "uppercase", marginBottom: 8 }}>
            Notes Library ({notes.length})
          </div>
          <input
            type="text"
            placeholder="Search notes or topics..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{
              ...SANS,
              width: "100%",
              padding: "6px 10px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              fontSize: 12,
              outline: "none",
            }}
          />
        </div>
        <div style={{ flex: 1, overflowY: "auto", padding: 8 }}>
          {filteredNotes.map((n) => {
            const isSelected = activeNote?.id === n.id;
            return (
              <button
                key={n.id}
                onClick={() => setActiveId(n.id)}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "9px 10px",
                  marginBottom: 4,
                  borderRadius: 6,
                  border: `1px solid ${isSelected ? T.actionBase : "transparent"}`,
                  background: isSelected ? T.actionBg : "transparent",
                  cursor: "pointer",
                }}
              >
                <div style={{ ...SANS, fontSize: 12, fontWeight: isSelected ? 700 : 600, color: isSelected ? T.actionBase : T.textPrimary, lineHeight: 1.35 }}>
                  {n.title}
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6, marginTop: 4 }}>
                  <span style={{ ...SANS, fontSize: 10, color: T.textMuted, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {n.category}
                  </span>
                  {n.detected_monikers_json.length > 0 && (
                    <span style={{ ...MONO, fontSize: 10, color: T.aiBase, flexShrink: 0 }}>
                      ✦ {n.detected_monikers_json.length}
                    </span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Center Editor / Preview */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden", minWidth: 0 }}>
        <div
          style={{
            padding: "10px 20px",
            background: T.cardBg,
            borderBottom: `1px solid ${T.border}`,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 10,
            flexWrap: "nowrap",
            flexShrink: 0,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
            <div style={{ display: "flex", background: T.appBg, border: `1px solid ${T.border}`, borderRadius: 6, padding: 2, flexShrink: 0 }}>
              <button
                onClick={() => setPreviewMode(true)}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 600,
                  padding: "4px 10px",
                  borderRadius: 4,
                  border: "none",
                  background: previewMode ? T.cardBg : "transparent",
                  color: previewMode ? T.textPrimary : T.textMuted,
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                }}
              >
                Resolved Preview
              </button>
              <button
                onClick={() => setPreviewMode(false)}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 600,
                  padding: "4px 10px",
                  borderRadius: 4,
                  border: "none",
                  background: !previewMode ? T.cardBg : "transparent",
                  color: !previewMode ? T.textPrimary : T.textMuted,
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                }}
              >
                Edit Template
              </button>
            </div>
            {savedBanner && (
              <span style={{ ...SANS, fontSize: 11.5, fontWeight: 600, color: T.okBase, whiteSpace: "nowrap" }}>
                ✓ {savedBanner}
              </span>
            )}
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexShrink: 0 }}>
            {onOpenPublishing && (
              <button
                onClick={onOpenPublishing}
                style={{
                  ...SANS,
                  fontSize: 11.5,
                  fontWeight: 600,
                  padding: "6px 11px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  background: T.cardBg,
                  color: T.textPrimary,
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                }}
              >
                Preview in Sidewinder →
              </button>
            )}
            <button
              disabled={saving || !isDirty}
              onClick={handleSave}
              style={{
                ...SANS,
                fontSize: 12,
                fontWeight: 700,
                padding: "6px 14px",
                borderRadius: 6,
                border: "none",
                background: isDirty ? T.actionBase : T.border,
                color: isDirty ? "#fff" : T.textMuted,
                cursor: isDirty ? "pointer" : "not-allowed",
                whiteSpace: "nowrap",
              }}
            >
              {saving ? "Saving..." : "Save Note"}
            </button>
          </div>
        </div>

        <div style={{ flex: 1, overflowY: previewMode ? "auto" : "hidden", padding: "18px 24px", display: "flex", flexDirection: "column" }}>
          {activeNote && (
            <div
              style={{
                maxWidth: 820,
                width: "100%",
                margin: "0 auto",
                background: T.cardBg,
                border: `1px solid ${T.border}`,
                borderRadius: 10,
                padding: "20px 24px",
                display: "flex",
                flexDirection: "column",
                flex: previewMode ? undefined : 1,
                minHeight: 0,
              }}
            >
              {previewMode ? (
                <>
                  <div style={{ ...MONO, fontSize: 10.5, color: T.textMuted, textTransform: "uppercase", marginBottom: 6 }}>
                    {activeNote.category} · {activeNote.note_key}
                  </div>
                  <h2 style={{ ...SANS, margin: "0 0 16px", fontSize: 18, fontWeight: 700, color: T.textPrimary }}>
                    {draftTitle}
                  </h2>
                  <div style={{ ...SANS, fontSize: 13.5, color: T.textPrimary, lineHeight: 1.75, whiteSpace: "pre-wrap" }}>
                    {renderResolvedBody(draftBody)}
                  </div>
                </>
              ) : (
                <>
                  <div style={{ marginBottom: 12, flexShrink: 0 }}>
                    <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 5 }}>
                      NOTE TITLE
                    </label>
                    <input
                      value={draftTitle}
                      onChange={(e) => setDraftTitle(e.target.value)}
                      style={{
                        ...SANS,
                        width: "100%",
                        padding: "9px 12px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        fontSize: 14,
                        fontWeight: 600,
                      }}
                    />
                  </div>
                  <div style={{ flex: 1, display: "flex", flexDirection: "column", minHeight: 0 }}>
                    <label style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textMuted, display: "block", marginBottom: 5, flexShrink: 0 }}>
                      BODY TEMPLATE (CLICK MONIKERS ON THE RIGHT TO INSERT)
                    </label>
                    <textarea
                      value={draftBody}
                      onChange={(e) => setDraftBody(e.target.value)}
                      style={{
                        ...MONO,
                        width: "100%",
                        flex: 1,
                        minHeight: 260,
                        padding: "12px",
                        borderRadius: 6,
                        border: `1px solid ${T.border}`,
                        fontSize: 12.5,
                        lineHeight: 1.65,
                        resize: "none",
                      }}
                    />
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Right Dynamic Monikers Sidebar */}
      <div
        style={{
          width: 270,
          background: T.cardBg,
          borderLeft: `1px solid ${T.border}`,
          display: "flex",
          flexDirection: "column",
          flexShrink: 0,
        }}
      >
        <div style={{ padding: "12px 14px", borderBottom: `1px solid ${T.border}` }}>
          <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.aiBase, textTransform: "uppercase" }}>
            ✦ Live Dynamic Monikers ({monikerEntries.length})
          </div>
          <div style={{ ...SANS, fontSize: 11, color: T.textMuted, marginTop: 3 }}>
            Click any moniker to insert into the note template.
          </div>
        </div>
        <div style={{ flex: 1, overflowY: "auto", padding: 10 }}>
          {monikerEntries.length === 0 ? (
            <div style={{ ...SANS, fontSize: 12, color: T.textMuted, padding: 8 }}>
              No dynamic monikers detected for this document.
            </div>
          ) : (
            monikerEntries.map(([key, value]) => (
              <button
                key={key}
                onClick={() => insertMoniker(key)}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "8px 10px",
                  marginBottom: 6,
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  background: T.appBg,
                  cursor: "pointer",
                }}
              >
                <div style={{ ...MONO, fontSize: 10.5, fontWeight: 700, color: T.aiBase }}>
                  {`{{${key}}}`}
                </div>
                <div style={{ ...SANS, fontSize: 12, fontWeight: 600, color: T.textPrimary, marginTop: 2, wordBreak: "break-word" }}>
                  {value}
                </div>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
