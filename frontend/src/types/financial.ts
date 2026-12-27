export type FinancialExtractionStatus =
  | 'READY'
  | 'PROCESSING'
  | 'SUCCESS'
  | 'PARTIAL'
  | 'NEEDS_REVIEW'
  | 'FAILED';

export type FinancialCellType =
  | 'number'
  | 'percent'
  | 'text'
  | 'boolean'
  | 'blank'
  | 'nil'
  | 'note_ref';

export type FinancialRowType =
  | 'abstract'
  | 'item'
  | 'total'
  | 'boolean'
  | 'text_block'
  | 'eps'
  | 'header';

export interface FinancialFileSummary {
  id: string;
  filename: string;
  size_bytes: number;
  size_formatted: string;
  page_count: number;
  status: FinancialExtractionStatus;
  status_label: string;
  progress: number;
  stage_message: string;
  error_message?: string | null;
  uploaded_at?: number;
  has_result: boolean;
  company_name?: string | null;
  financial_year?: string | null;
  row_count: number;
  column_count: number;
  detected_pages: number[];
}

export interface FinancialCell {
  raw: string;
  numeric: number | null;
  unit?: string | null;
  type: FinancialCellType;
  needs_review?: boolean;
}

export interface FinancialRow {
  id: string;
  order: number;
  label: string;
  cells: FinancialCell[];
  row_type: FinancialRowType;
  indent_level: number;
  parent_section: string;
  note_ref?: string;
  source_page?: number | null;
  source_table?: string;
  raw_snippet?: string;
  needs_review?: boolean;
  review_note?: string;
  edited?: boolean;
}

export interface FinancialColumn {
  label: string;
  raw_header: string;
  subtitle?: string;
}

export interface FinancialMetadata {
  company_name: string;
  cin: string;
  pan?: string;
  financial_year: string;
  report_type: string;
  currency: string;
  unit: string;
  board_approval_date?: string;
  source_filename: string;
}

export interface ValidationCheck {
  name: string;
  formula: string;
  expected: number | null;
  computed: number | null;
  diff: number | null;
  status: 'PASS' | 'WARN' | 'SKIP';
}

export interface FinancialValidation {
  status: FinancialExtractionStatus;
  checks: ValidationCheck[];
  warnings: string[];
  review_count?: number;
  confidence?: number;
  notes?: string[];
  detection_debug?: Record<string, unknown>;
}

export interface FinancialSummary {
  total_rows: number;
  numeric_rows: number;
  abstract_rows: number;
  review_rows: number;
  column_count: number;
  checks_passed: number;
  checks_total: number;
}

export interface FinancialExtractionResult {
  source_filename: string;
  total_pages: number;
  status: FinancialExtractionStatus;
  status_label: string;
  metadata: FinancialMetadata;
  columns: FinancialColumn[];
  rows: FinancialRow[];
  detected_pages: number[];
  primary_pages?: number[];
  eps_pages?: number[];
  extraction_methods?: string[];
  validation: FinancialValidation;
  summary: FinancialSummary;
  error_message?: string | null;
  extracted_at?: string;
}
