import { getStoredAccessToken } from "./api";

export interface StpFundGroup {
  id: string;
  group_code: string;
  client_name: string;
  group_name: string;
  regime: string;
  accounting_standard: string;
  isolation_namespace: string;
  default_template_id: string | null;
  default_template_name?: string | null;
  fund_count: number;
  total_net_assets: string;
}

export interface StpFormattingConfig {
  unit_scale: "EXACT" | "THOUSANDS" | "MILLIONS";
  decimal_places: number;
  rounding_method: "LARGEST_REMAINDER" | "HALF_UP";
  negative_format: "PARENTHESES" | "MINUS" | "RED_PARENTHESES";
  zero_display: "DASH" | "HYPHEN" | "ZERO";
  currency_symbol: string;
  currency_symbol_mode: "FIRST_AND_TOTAL" | "EVERY_ROW" | "NONE";
  show_zero_rows: boolean;
  include_prior_period: boolean;
  statement_order: string[];
  soi_grouping: "ASSET_CLASS" | "SECTOR" | "FAIR_VALUE_LEVEL";
  section_labels: Record<string, string>;
}

export interface StpMappingRule {
  id: string;
  account_pattern: string;
  match_type: "prefix" | "exact" | "range" | "category";
  statement_type: "SOA" | "SOO" | "SCNA";
  section_key: string;
  section_label: string;
  line_key: string;
  line_label: string;
  sign_convention: "AS_IS" | "NEGATE" | "ABS";
  indent_level: number;
  row_order: number;
}

export interface StpWorkpaperRule {
  key: string;
  var_key: string;
  name: string;
  category: string;
  formula: string;
  unit: string;
  decimals: number;
  parameters: Record<string, number | string>;
  is_enabled: boolean;
  manual_override_value?: string | number | null;
  override_reason?: string | null;
}

export interface StpReportTemplate {
  id: string;
  code: string;
  name: string;
  description: string | null;
  scope_level: "SYSTEM" | "CLIENT_GROUP" | "FUND_OVERRIDE";
  regime: string;
  parent_template_id: string | null;
  fund_group_id: string | null;
  fund_group_name?: string | null;
  fund_id: string | null;
  version: number;
  is_active: boolean;
  formatting_json: Partial<StpFormattingConfig>;
  mapping_rules_json: StpMappingRule[];
  workpaper_rules_json: StpWorkpaperRule[];
  style_overrides_json: Record<string, any>;
  updated_at: string;
}

export interface StpTrialBalanceRow {
  id: string;
  account_code: string;
  account_name: string;
  account_category: string;
  currency: string;
  debit: string;
  credit: string;
  ending_balance: string;
  prior_balance: string | null;
  mapped_rule_id: string | null;
  mapped_statement: string | null;
  mapped_section: string | null;
  mapped_line_label: string | null;
  sign_convention: string | null;
  is_mapped: boolean;
}

export interface StpHoldingRow {
  id: string;
  security_id: string;
  ticker: string | null;
  security_name: string;
  asset_class: string;
  sector: string;
  country: string;
  currency: string;
  fair_value_level: string;
  quantity: string;
  cost_basis: string;
  market_value: string;
}

export interface StpWorkpaperResult {
  id: string;
  workpaper_key: string;
  var_key: string;
  name: string;
  category: string;
  formula: string;
  computed_value: string;
  override_value: string | null;
  effective_value: string;
  formatted_value: string;
  unit: string;
  is_overridden: boolean;
  override_reason: string | null;
  lineage: {
    referenced_vars?: Record<string, string>;
    parameters?: Record<string, any>;
    inheritance?: string;
  };
  computed_at: string;
}

export interface StpCrossCheckResult {
  id: string;
  rule_code: string;
  title: string;
  category: string;
  lhs_label: string;
  lhs_value: string;
  rhs_label: string;
  rhs_value: string;
  variance: string;
  tolerance: string;
  status: "PASS" | "FAIL" | "WARN";
  details: Record<string, any>;
  computed_at: string;
}

export interface StpIngestionFeed {
  id: string;
  fund_id: string;
  fund_code: string;
  fund_name: string;
  client_name: string;
  fund_group_id: string | null;
  fund_group_name: string | null;
  feed_type: "TRIAL_BALANCE" | "HOLDINGS";
  source_system: string;
  filename: string;
  row_count: number;
  status: string;
  checksum_sha256: string;
  created_at: string;
}

export interface StpPipelineResponse {
  fund_id: string;
  fund_code: string;
  fund_name: string;
  client_name: string;
  fund_group: StpFundGroup | null;
  period_label: string | null;
  primary_document_id: string | null;
  effective_template_id: string | null;
  effective_template_name: string;
  effective_template_version: number;
  template_chain: Array<{
    id: string;
    code: string;
    name: string;
    scope_level: "SYSTEM" | "CLIENT_GROUP" | "FUND_OVERRIDE";
    version: number;
    fund_group_id: string | null;
    fund_id: string | null;
  }>;
  formatting: StpFormattingConfig;
  mapping_rules: StpMappingRule[];
  workpaper_rules: StpWorkpaperRule[];
  style_overrides: Record<string, any>;
  inheritance_map: Record<string, "SYSTEM" | "CLIENT_GROUP" | "FUND_OVERRIDE">;
  available_templates: StpReportTemplate[];
  batches: StpIngestionFeed[];
  trial_balance: StpTrialBalanceRow[];
  holdings: StpHoldingRow[];
  workpapers: StpWorkpaperResult[];
  cross_checks: StpCrossCheckResult[];
  statements: any[];
  monikers: Record<string, string>;
  has_raw_data: boolean;
}

export interface StpRunFundSummary {
  fund_id: string;
  fund_code: string;
  fund_name: string;
  template_id: string | null;
  template_name: string;
  template_version: number;
  statements_generated: number;
  workpapers_computed: number;
  cross_checks_passed: number;
  cross_checks_total: number;
  unmapped_accounts: number;
  net_assets: string;
  primary_document_id: string | null;
}

export interface StpPropagateResponse {
  template_id: string;
  template_name: string;
  fund_group_id: string;
  funds_processed: number;
  elapsed_ms: number;
  results: StpRunFundSummary[];
}

async function stpFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredAccessToken();
  const base = import.meta.env.VITE_API_BASE_URL ?? "";
  const headers: Record<string, string> = {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
    ...(init?.headers as Record<string, string> | undefined),
  };
  const resp = await fetch(`${base}${path}`, { ...init, headers });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      if (errBody?.detail) detail = String(errBody.detail);
    } catch {
      // ignore json parse error
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export const stpApi = {
  listFundGroups: () => stpFetch<StpFundGroup[]>("/api/v1/stp/fund-groups"),
  listTemplates: (fundGroupId?: string) =>
    stpFetch<StpReportTemplate[]>(
      fundGroupId
        ? `/api/v1/stp/templates?fund_group_id=${encodeURIComponent(fundGroupId)}`
        : "/api/v1/stp/templates"
    ),
  updateTemplate: (
    templateId: string,
    payload: {
      name?: string;
      description?: string;
      formatting_json?: Partial<StpFormattingConfig>;
      mapping_rules_json?: StpMappingRule[];
      workpaper_rules_json?: StpWorkpaperRule[];
      style_overrides_json?: Record<string, any>;
      propagate_to_group?: boolean;
    }
  ) =>
    stpFetch<StpReportTemplate>(`/api/v1/stp/templates/${templateId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  propagateTemplate: (templateId: string, fundGroupId?: string) =>
    stpFetch<StpPropagateResponse>(
      fundGroupId
        ? `/api/v1/stp/templates/${templateId}/propagate?fund_group_id=${encodeURIComponent(fundGroupId)}`
        : `/api/v1/stp/templates/${templateId}/propagate`,
      { method: "POST" }
    ),
  getFundPipeline: (fundId: string) =>
    stpFetch<StpPipelineResponse>(`/api/v1/stp/funds/${fundId}/pipeline`),
  updateFundSettings: (
    fundId: string,
    payload: {
      target_scope?: "FUND_OVERRIDE" | "CLIENT_GROUP";
      formatting_json?: Partial<StpFormattingConfig>;
      mapping_rules_json?: StpMappingRule[];
      workpaper_rules_json?: StpWorkpaperRule[];
      style_overrides_json?: Record<string, any>;
      propagate_to_group?: boolean;
      reset_fund_override?: boolean;
    }
  ) =>
    stpFetch<StpRunFundSummary>(`/api/v1/stp/funds/${fundId}/settings`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  recomputeFund: (fundId: string) =>
    stpFetch<StpRunFundSummary>(`/api/v1/stp/funds/${fundId}/recompute`, { method: "POST" }),
  ingestRawFeed: (
    fundId: string,
    file: File,
    feedType: "TRIAL_BALANCE" | "HOLDINGS",
    sourceSystem = "Manual Upload"
  ) => {
    const form = new FormData();
    form.append("file", file);
    form.append("feed_type", feedType);
    form.append("source_system", sourceSystem);
    form.append("auto_recompute", "true");
    return stpFetch<StpRunFundSummary>(`/api/v1/stp/funds/${fundId}/ingest`, {
      method: "POST",
      body: form,
    });
  },
  listFeeds: (fundGroupId?: string) =>
    stpFetch<StpIngestionFeed[]>(
      fundGroupId
        ? `/api/v1/stp/feeds?fund_group_id=${encodeURIComponent(fundGroupId)}`
        : "/api/v1/stp/feeds"
    ),
};
