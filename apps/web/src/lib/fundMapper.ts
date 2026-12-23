import type { components } from "@torrance/api-client";
import type { FundSeed } from "../types";

export type ApiFundResponse = components["schemas"]["FundResponse"];
export type ApiFundWorkspaceResponse = components["schemas"]["FundWorkspaceResponse"];
export type ApiDocumentWorkspaceResponse = components["schemas"]["DocumentWorkspaceResponse"];
export type ApiDocumentListItem = components["schemas"]["DocumentListItem"];

export function mapApiFundToFundSeed(f: ApiFundResponse): FundSeed {
  const filings: string[] = [];
  if (f.sec_form) filings.push(f.sec_form);
  if (f.registration_form && f.registration_form !== "UNKNOWN") {
    filings.push(f.registration_form);
  }
  if ((f.tsr_count ?? 0) > 0) {
    filings.push(`TSR (${f.tsr_count})`);
  }

  return {
    fund_id: f.fund_code,
    name: f.name,
    series: f.series || (f.cik ? `CIK ${f.cik}` : "Primary Series"),
    client: f.client_name,
    period: f.latest_period_label || "Current Period",
    net_assets: Number(f.net_assets || 0),
    prior_net_assets: 0,
    sla_days: 30,
    assignedTo: "",
    fundType: f.fund_type,
    requiredFilings: filings,
    isRealBackend: true,
    dbId: f.id,
    lifecycleStatus: f.lifecycle_status,
    publishingMode: f.publishing_mode,
    cik: f.cik ?? null,
    secForm: f.sec_form ?? null,
    registrationForm: f.registration_form ?? null,
    statementCount: f.statement_count ?? 0,
    noteCount: f.note_count ?? 0,
    documentCount: f.document_count ?? 0,
    tsrCount: f.tsr_count ?? 0,
    primaryDocumentId: f.primary_document_id ?? null,
    periods: f.periods ?? (f.latest_period_label ? [f.latest_period_label] : []),
    shareClasses: (f.share_classes ?? []).map((sc) => ({
      class_name: sc.class_name,
      ticker: sc.ticker ?? null,
      expense_ratio: sc.expense_ratio ?? null,
      cost_per_10k: sc.cost_per_10k ?? null,
      tsr_document_id: sc.tsr_document_id,
    })),
  };
}
