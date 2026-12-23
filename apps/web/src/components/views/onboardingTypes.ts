export type FilingCategory = "N_CSR" | "PROSPECTUS";

export type OnboardingSource = "sec" | "upload";

export type WizardStep = 1 | 2 | 3 | 4;

export type RegulatoryRegime =
  | "EXEMPT_PRIVATE"
  | "NON_US_OFFSHORE"
  | "NON_SEC_INSTITUTIONAL"
  | "SEC_REGISTERED";

export type DocumentPurpose =
  | "ANNUAL_FINANCIALS"
  | "INTERIM_FINANCIALS"
  | "QUARTERLY_REPORT"
  | "OFFERING_DOC"
  | "EXCEL_STATEMENTS";

export const REGIME_OPTIONS: {
  value: RegulatoryRegime;
  label: string;
  shortLabel: string;
  sublabel: string;
  defaultStructure: string;
}[] = [
  {
    value: "EXEMPT_PRIVATE",
    label: "Exempt / Private Fund",
    shortLabel: "Exempt / Private",
    sublabel: "Reg D · 3(c)(1) / 3(c)(7) · Non-SEC",
    defaultStructure: "Private Equity",
  },
  {
    value: "NON_US_OFFSHORE",
    label: "Non-U.S. / Offshore",
    shortLabel: "Offshore / Non-U.S.",
    sublabel: "Cayman · UCITS · AIFMD · SICAV",
    defaultStructure: "Offshore / Cayman Fund",
  },
  {
    value: "NON_SEC_INSTITUTIONAL",
    label: "Non-SEC Institutional",
    shortLabel: "Institutional",
    sublabel: "CIT · CPO/CTA · SMA · Pension",
    defaultStructure: "Collective Investment Trust (CIT)",
  },
  {
    value: "SEC_REGISTERED",
    label: "SEC Registered (1940 Act)",
    shortLabel: "1940 Act",
    sublabel: "OEF · ETF · CEF · Interval · BDC · UIT",
    defaultStructure: "Open-End Mutual Fund (OEF)",
  },
];

export const FUND_STRUCTURE_GROUPS: { group: string; options: string[] }[] = [
  {
    group: "Exempt / Private Funds (Non-SEC)",
    options: [
      "Private Equity",
      "Hedge Fund",
      "Private Credit",
      "Real Estate / Infrastructure",
      "Venture Capital",
      "Fund of Funds",
    ],
  },
  {
    group: "Non-U.S. / Offshore Vehicles",
    options: ["Offshore / Cayman Fund", "UCITS / AIFMD", "Luxembourg SICAV"],
  },
  {
    group: "Non-SEC Institutional Vehicles",
    options: [
      "Collective Investment Trust (CIT)",
      "Commodity Pool (CPO / CTA)",
      "Separately Managed Account (SMA)",
      "Pension / Endowment",
    ],
  },
  {
    group: "SEC Registered (1940 Act)",
    options: [
      "Open-End Mutual Fund (OEF)",
      "Exchange-Traded Fund (ETF)",
      "Closed-End Fund (CEF)",
      "Interval / Tender Offer Fund",
      "Business Development Company (BDC)",
      "Money Market Fund (2a-7)",
      "Unit Investment Trust (UIT)",
    ],
  },
];

export const DOCUMENT_PURPOSE_OPTIONS: { value: DocumentPurpose; label: string }[] = [
  { value: "ANNUAL_FINANCIALS", label: "Annual Financial Statements" },
  { value: "INTERIM_FINANCIALS", label: "Semi-Annual / Interim Financials" },
  { value: "QUARTERLY_REPORT", label: "Quarterly Investor / Partner Report" },
  { value: "OFFERING_DOC", label: "Offering Memorandum / PPM / Prospectus" },
  { value: "EXCEL_STATEMENTS", label: "Excel Statements Direct" },
];

export const ACCOUNTING_STANDARD_OPTIONS = [
  "US GAAP (ASC 946)",
  "IFRS",
  "Tax Basis",
  "Statutory / Local GAAP",
];

export const BASE_CURRENCY_OPTIONS = ["USD", "EUR", "GBP", "CAD", "CHF", "JPY"];

export function getFormatBadgeStyle(labelOrFilename: string): {
  label: string;
  bg: string;
  color: string;
  border: string;
} {
  const lower = labelOrFilename.toLowerCase();
  if (lower === "csv" || lower.endsWith(".csv")) {
    return { label: "CSV", bg: "#eef2ff", color: "#3730a3", border: "#c7d2fe" };
  }
  if (lower === "excel" || lower.endsWith(".xlsx") || lower.endsWith(".xlsm")) {
    return { label: "EXCEL", bg: "#ecfdf5", color: "#047857", border: "#a7f3d0" };
  }
  if (lower === "word" || lower.endsWith(".docx")) {
    return { label: "WORD", bg: "#eff6ff", color: "#1d4ed8", border: "#bfdbfe" };
  }
  if (lower === "zip" || lower.endsWith(".zip")) {
    return { label: "ZIP", bg: "#f5f3ff", color: "#6d28d9", border: "#ddd6fe" };
  }
  return { label: "PDF", bg: "#fef2f2", color: "#b91c1c", border: "#fecaca" };
}

export interface TsrDocumentRef {
  document_id: string;
  class_name: string;
  ticker?: string | null;
  title: string;
}

export interface OnboardingResult {
  fund_id: string;
  fund_code: string;
  fund_name: string;
  lifecycle_status: string;
  period_id: string;
  period_label: string;
  sec_filing_id?: string | null;
  form_type: string;
  filing_category?: FilingCategory | null;
  regulatory_regime?: string | null;
  fund_structure?: string | null;
  source_formats?: string[];
  document_id: string;
  style_library_id: string;
  statement_count: number;
  note_count: number;
  moniker_count: number;
  tsr_documents: TsrDocumentRef[];
  steps_completed: string[];
  fund_group_id?: string | null;
  fund_group_name?: string | null;
  template_id?: string | null;
  template_name?: string | null;
  stp_executed?: boolean;
  tb_rows_ingested?: number;
  holdings_ingested?: number;
  cross_checks_passed?: number;
  cross_checks_total?: number;
}

export interface BatchOnboardingResult {
  cik: string;
  entity_name: string;
  accession_number: string;
  form_type: string;
  filing_category: FilingCategory;
  registration_form: string;
  filing_purpose: string;
  is_n1a_filer: boolean;
  total_funds_onboarded: number;
  total_statements: number;
  total_notes: number;
  total_tsr_documents: number;
  fund_group_id?: string | null;
  fund_group_name?: string | null;
  template_id?: string | null;
  template_name?: string | null;
  funds: OnboardingResult[];
}

export interface DiscoveredShareClass {
  class_name: string;
  ticker?: string | null;
  cost_per_10k?: string | null;
  expense_ratio?: string | null;
}

export interface DiscoveredFund {
  index: number;
  fund_name: string;
  detected_statements: string[];
  has_notes: boolean;
  is_combined_trust: boolean;
  share_classes: DiscoveredShareClass[];
}

export interface InspectResult {
  cik: string;
  entity_name: string;
  accession_number: string;
  form_type: string;
  filing_category: FilingCategory;
  registration_form: string;
  filing_purpose: string;
  is_n1a_filer: boolean;
  will_build_tsr: boolean;
  total_tsr_classes: number;
  raw_size_bytes: number;
  funds: DiscoveredFund[];
}

export interface DetectedFileSlice {
  file_id: string;
  filename: string;
  format_label: string;
  size_bytes: number;
  sheet_names?: string[] | null;
  page_range?: number[] | null;
  file_role?: string;
}

export interface DetectedBulkFund {
  item_id: string;
  fund_name: string;
  client_name: string;
  regulatory_regime: RegulatoryRegime;
  fund_structure: string;
  document_purpose: DocumentPurpose;
  accounting_standard: string;
  base_currency: string;
  publishing_mode: "FULL" | "SIDEWINDER_STANDALONE";
  report_date?: string | null;
  confidence: number;
  needs_review: boolean;
  evidence: string[];
  source_formats: string[];
  estimated_statements: number;
  estimated_notes: number;
  files: DetectedFileSlice[];
  has_trial_balance?: boolean;
  has_holdings?: boolean;
  stp_ready?: boolean;
  detected_unit_scale?: string;
}

export interface EditableBulkFund extends DetectedBulkFund {
  included: boolean;
  fund_code: string;
  overridden: boolean;
  confirmed: boolean;
  original_regime: RegulatoryRegime;
  original_structure: string;
}

export interface BulkInspectResponse {
  batch_id: string;
  total_files_received: number;
  total_funds_detected: number;
  needs_review_count: number;
  warnings: string[];
  funds: DetectedBulkFund[];
}

export interface BulkJobItemStatus {
  item_id: string;
  fund_name: string;
  fund_structure: string;
  regulatory_regime: string;
  status: "QUEUED" | "PROCESSING" | "COMPLETED" | "FAILED";
  error?: string | null;
  result?: OnboardingResult | null;
}

export interface BulkJobStatus {
  job_id: string;
  batch_id: string;
  status: "RUNNING" | "COMPLETED" | "COMPLETED_WITH_ERRORS" | "FAILED";
  total_funds: number;
  completed_funds: number;
  failed_funds: number;
  total_statements: number;
  total_notes: number;
  started_at: string;
  finished_at?: string | null;
  items: BulkJobItemStatus[];
}
