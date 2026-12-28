export type FiguresExtractionStatus =
  | 'READY'
  | 'PROCESSING'
  | 'SUCCESS'
  | 'PARTIAL'
  | 'NOT_FOUND'
  | 'NEEDS_REVIEW'
  | 'FAILED';

export interface MetricCatalogItem {
  id: string;
  label: string;
  category: string;
  is_derived_capable?: boolean;
  is_percent?: boolean;
}

export interface FiguresFileSummary {
  id: string;
  filename: string;
  size_bytes: number;
  size_formatted: string;
  page_count: number;
  status: FiguresExtractionStatus;
  status_label: string;
  progress: number;
  stage_message: string;
  error_message?: string | null;
  uploaded_at?: number;
  has_result: boolean;
  company_name?: string | null;
  financial_year?: string | null;
  metrics_count: number;
  found_count: number;
}

export interface FigureCellValue {
  raw: string;
  numeric: number | null;
  unit?: string | null;
  type: 'number' | 'percent' | 'boolean' | 'text' | 'blank' | 'nil' | 'missing';
  is_calculated?: boolean;
}

export interface FigureComponentRef {
  name: string;
  source_page?: number | null;
  section?: string;
}

export interface FigureCandidate {
  label: string;
  section: string;
  source_page?: number | null;
  values: Record<string, string>;
}

export interface ExtractedFigureRow {
  metric_id: string;
  metric_label: string;
  category: string;
  is_custom: boolean;
  value_type: 'number' | 'percent';
  status: 'FOUND' | 'CALCULATED' | 'REVIEW' | 'NOT_FOUND';
  status_label: string;
  matched_label: string;
  values: Record<string, FigureCellValue>;
  source_section: string;
  source_page?: number | null;
  raw_snippet?: string;
  formula?: string;
  components?: FigureComponentRef[];
  candidates?: FigureCandidate[];
  edited?: boolean;
}

export interface FiguresMetadata {
  company_name: string;
  cin: string;
  pan?: string;
  financial_year: string;
  report_type: string;
  currency: string;
  unit: string;
  source_filename: string;
}

export interface FiguresExtractionResult {
  file_id?: string;
  filename?: string;
  source_filename: string;
  total_pages: number;
  status: FiguresExtractionStatus;
  status_label: string;
  metadata: FiguresMetadata;
  columns: { label: string }[];
  metrics: ExtractedFigureRow[];
  detected_sections: {
    pnl?: number[];
    balance_sheet?: number[];
    cash_flow?: number[];
    notes_scanned?: number;
  };
  summary: {
    requested: number;
    found_reported: number;
    calculated: number;
    needs_review: number;
    not_found: number;
    column_count: number;
  };
  error_message?: string | null;
  extracted_at?: string;
}
