import React from "react";
import { T, MONO, SANS } from "../../theme/tokens";
import type { FundSeed } from "../../types";

const TAB_DESCRIPTIONS: Record<string, { title: string; subtitle: string; icon: string }> = {
  exceptions: {
    icon: "⚡",
    title: "Automated Close Exceptions — Awaiting Trial Balance",
    subtitle:
      "Exception detection runs once live General Ledger, Holdings, and Capital Activity feeds are connected in Slice 2.",
  },
  ai_log: {
    icon: "✦",
    title: "AI Decision Log — Awaiting Close Runs",
    subtitle:
      "Autonomous reconciliation traces and confidence logs will populate here as soon as accounting feeds run through the Close Engine.",
  },
  explorer: {
    icon: "🗂",
    title: "Data Explorer — No Trial Balance Loaded Yet",
    subtitle:
      "Connect Trial Balance, Holdings, FX, and Transfer Agent feeds (or upload Excel schedules) in Slice 2 to inspect canonical accounting rows.",
  },
  journals: {
    icon: "📒",
    title: "Journal Entries — Awaiting Ledger Integration",
    subtitle:
      "Adjusting and top-side journal entries with full audit trail will activate once the Close Ledger is connected in Slice 2.",
  },
  workpapers: {
    icon: "📐",
    title: "Workpapers — Awaiting Raw Accounting Feeds",
    subtitle:
      "Dynamic GAAP workpaper calculations and moniker bindings will compute directly from live Trial Balance feeds in Slice 2.",
  },
  cross_checks: {
    icon: "✓",
    title: "Cross Checks — Awaiting Accounting Feeds",
    subtitle:
      "Cross-statement tie-outs (SOA ↔ SOI ↔ SCNA ↔ Financial Highlights) activate when accounting source feeds are ingested in Slice 2.",
  },
  lpa_terms: {
    icon: "📜",
    title: "Key Economic Terms — Awaiting Governing Docs / Feeds",
    subtitle:
      "Fee schedules and economic term verifications will cross-check against live fee accruals in Slice 2.",
  },
};

export function Slice2PendingState({
  tabKey,
  fund,
  onJumpToTab,
}: {
  tabKey: string;
  fund: FundSeed;
  onJumpToTab: (tab: string) => void;
}) {
  const info = TAB_DESCRIPTIONS[tabKey] ?? {
    icon: "🔌",
    title: "Connect Accounting Feeds (Slice 2)",
    subtitle: "This Close workflow activates once live Trial Balance & accounting feeds are connected.",
  };

  return (
    <div
      style={{
        flex: 1,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 32,
        background: T.appBg,
        overflowY: "auto",
      }}
    >
      <div
        style={{
          maxWidth: 640,
          width: "100%",
          background: T.cardBg,
          border: `1px solid ${T.border}`,
          borderRadius: 12,
          padding: "32px 36px",
          textAlign: "center",
          boxShadow: "0 2px 8px rgba(15, 23, 42, 0.04)",
        }}
      >
        <div
          style={{
            width: 48,
            height: 48,
            borderRadius: 12,
            background: T.actionBg,
            color: T.actionBase,
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            fontSize: 22,
            marginBottom: 14,
          }}
        >
          {info.icon}
        </div>
        <div style={{ display: "flex", justifyContent: "center", gap: 6, marginBottom: 10 }}>
          <span
            style={{
              ...MONO,
              fontSize: 10,
              fontWeight: 700,
              padding: "2px 8px",
              borderRadius: 4,
              background: T.warnBg,
              color: T.warnBase,
              border: `1px solid ${T.warnBorder}`,
            }}
          >
            {fund.lifecycleStatus || "CONFIGURING"}
          </span>
          <span
            style={{
              ...MONO,
              fontSize: 10,
              fontWeight: 700,
              padding: "2px 8px",
              borderRadius: 4,
              background: T.aiBg,
              color: T.aiBase,
              border: `1px solid ${T.aiBorder}`,
            }}
          >
            SLICE 2 · DATA FEEDS
          </span>
        </div>
        <div style={{ ...SANS, fontSize: 17, fontWeight: 700, color: T.textPrimary, marginBottom: 8 }}>
          {info.title}
        </div>
        <div style={{ ...SANS, fontSize: 13, color: T.textMuted, lineHeight: 1.6, marginBottom: 22 }}>
          {info.subtitle}
        </div>
        <div
          style={{
            background: T.appBg,
            border: `1px solid ${T.border}`,
            borderRadius: 8,
            padding: "12px 16px",
            marginBottom: 22,
            textAlign: "left",
          }}
        >
          <div style={{ ...SANS, fontSize: 11, fontWeight: 700, color: T.textPrimary, marginBottom: 4 }}>
            Already Live for {fund.name} (Slice 1 SEC Onboarding):
          </div>
          <div style={{ ...SANS, fontSize: 12, color: T.textMuted }}>
            {fund.statementCount ?? 0} harvested GAAP statement{(fund.statementCount ?? 0) === 1 ? "" : "s"} ·{" "}
            {fund.noteCount ?? 0} structured Note{(fund.noteCount ?? 0) === 1 ? "" : "s"} with dynamic monikers
            {(fund.tsrCount ?? 0) > 0
              ? ` · ${fund.tsrCount} per-class Tailored Shareholder Report${fund.tsrCount === 1 ? "" : "s"} (TSR)`
              : ""}
            .
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "center", flexWrap: "wrap" }}>
          <button
            onClick={() => onJumpToTab("statements")}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 700,
              padding: "8px 14px",
              borderRadius: 6,
              border: "none",
              background: T.actionBase,
              color: "#fff",
              cursor: "pointer",
            }}
          >
            View Financial Statements
          </button>
          <button
            onClick={() => onJumpToTab("footnotes")}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 600,
              padding: "8px 14px",
              borderRadius: 6,
              border: `1px solid ${T.border}`,
              background: T.cardBg,
              color: T.textPrimary,
              cursor: "pointer",
            }}
          >
            Open Footnote Editor
          </button>
          <button
            onClick={() => onJumpToTab("publishing")}
            style={{
              ...SANS,
              fontSize: 12,
              fontWeight: 600,
              padding: "8px 14px",
              borderRadius: 6,
              border: `1px solid ${T.aiBorder}`,
              background: T.aiBg,
              color: T.aiBase,
              cursor: "pointer",
            }}
          >
            Publishing (Sidewinder) →
          </button>
        </div>
      </div>
    </div>
  );
}
