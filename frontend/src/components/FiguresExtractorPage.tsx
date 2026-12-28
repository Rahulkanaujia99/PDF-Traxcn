import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react';
import {
  UploadCloud,
  FileText,
  Trash2,
  Play,
  Search,
  Plus,
  X,
  Check,
  Copy,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  XCircle,
  Clock,
  Loader2,
  Eye,
  FileSpreadsheet,
  FileDown,
  Building2,
  Calculator,
  Layers,
  ExternalLink,
  Info,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';
import confetti from 'canvas-confetti';
import { API_BASE } from '../config';
import { RollText } from './RollText';
import type {
  ExtractedFigureRow,
  FigureCellValue,
  FiguresExtractionResult,
  FiguresExtractionStatus,
  FiguresFileSummary,
  MetricCatalogItem,
} from '../types/figures';

interface FiguresExtractorPageProps {
  onFilesCountChange?: (count: number) => void;
}

const CATEGORY_ORDER = [
  'Revenue & Income',
  'Profitability',
  'Expenses',
  'Balance Sheet Metrics',
  'Cash Flow Metrics',
  'Other Metrics',
];

const formatFileSize = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

const STATUS_META: Record<
  FiguresExtractionStatus,
  { label: string; className: string; icon: React.ReactNode }
> = {
  READY: { label: 'Ready to Extract', className: 'fin-status-ready', icon: <Clock size={13} /> },
  PROCESSING: { label: 'Extracting...', className: 'fin-status-processing', icon: <Loader2 size={13} className="spin-slow" /> },
  SUCCESS: { label: 'Successfully Extracted', className: 'fin-status-success', icon: <CheckCircle2 size={13} /> },
  PARTIAL: { label: 'Partially Extracted', className: 'fin-status-partial', icon: <AlertTriangle size={13} /> },
  NOT_FOUND: { label: 'Not Found', className: 'fin-status-review', icon: <AlertCircle size={13} /> },
  NEEDS_REVIEW: { label: 'Needs Review', className: 'fin-status-review', icon: <AlertCircle size={13} /> },
  FAILED: { label: 'Extraction Failed', className: 'fin-status-failed', icon: <XCircle size={13} /> },
};

function parseEditedFigure(raw: string, prev: FigureCellValue): FigureCellValue {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.toLowerCase() === 'not found') {
    return { ...prev, raw: trimmed || 'Not Found', numeric: null, type: 'missing', is_calculated: false };
  }
  const isPct = trimmed.endsWith('%');
  let cleaned = trimmed.replace(/%$/, '').replace(/,/g, '').replace(/\s+/g, '');
  let neg = false;
  if (cleaned.startsWith('(') && cleaned.endsWith(')')) {
    neg = true;
    cleaned = cleaned.slice(1, -1);
  }
  if (/^[+-]?\d+(?:\.\d+)?$/.test(cleaned)) {
    const val = parseFloat(cleaned) * (neg ? -1 : 1);
    return {
      raw: trimmed,
      numeric: Number.isFinite(val) ? val : null,
      type: isPct ? 'percent' : 'number',
      is_calculated: false,
    };
  }
  return { raw: trimmed, numeric: null, type: 'text', is_calculated: false };
}

export const FiguresExtractorPage: React.FC<FiguresExtractorPageProps> = ({
  onFilesCountChange,
}) => {
  // Catalog & selection state
  const [catalog, setCatalog] = useState<MetricCatalogItem[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([
    'revenue_from_operations',
    'ebitda',
    'pbt',
    'pat',
    'finance_costs',
    'depreciation_amortisation',
  ]);
  const [metricSearch, setMetricSearch] = useState('');
  const [customMetrics, setCustomMetrics] = useState<string[]>([]);
  const [customInput, setCustomInput] = useState('');

  // Files & upload state
  const [files, setFiles] = useState<FiguresFileSummary[]>([]);
  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);

  // Results state (multi-company aware)
  const [allResults, setAllResults] = useState<FiguresExtractionResult[]>([]);
  const [viewMode, setViewMode] = useState<'company' | 'consolidated'>('company');
  const [activeFileId, setActiveFileId] = useState<string | null>(null);
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);

  // Edit / Copy / Export state
  const [editingCell, setEditingCell] = useState<{ fileId: string; metricId: string; fy: string } | null>(null);
  const [editingVal, setEditingVal] = useState('');
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [exportingType, setExportingType] = useState<'excel' | 'pdf' | null>(null);
  const [toast, setToast] = useState<{ type: 'error' | 'success'; msg: string } | null>(null);

  // Highlighted Source Verification Modal
  const [sourceModal, setSourceModal] = useState<{
    fileId: string;
    docName: string;
    pageNum: number;
    section: string;
    metricLabel: string;
    matchedLabel: string;
    valueHint: string;
    snippet?: string;
    formula?: string;
  } | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const prevProcessingRef = useRef<number>(0);

  const showToast = useCallback((msg: string, type: 'error' | 'success' = 'error') => {
    setToast({ type, msg });
    setTimeout(() => {
      setToast((prev) => (prev && prev.msg === msg ? null : prev));
    }, 4500);
  }, []);

  const fetchCatalog = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/figures/catalog`);
      if (res.ok) {
        const data = await res.json();
        setCatalog(data.metrics || []);
      }
    } catch (err) {
      console.error('[FiguresExtractor] catalog fetch error:', err);
    }
  }, []);

  const fetchFiles = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/figures/files`);
      if (!res.ok) return undefined;
      const data = await res.json();
      const list: FiguresFileSummary[] = data.files || [];
      setFiles(list);
      onFilesCountChange?.(list.length);
      return list;
    } catch (err) {
      console.error('[FiguresExtractor] fetchFiles error:', err);
      return undefined;
    }
  }, [onFilesCountChange]);

  const fetchAllResults = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/figures/results`);
      if (!res.ok) return;
      const data = await res.json();
      const list: FiguresExtractionResult[] = data.results || [];
      setAllResults(list);
      if (list.length > 0 && !activeFileId) {
        setActiveFileId(list[0].file_id || null);
      }
      if (list.length > 1) {
        setViewMode((prev) => prev);
      }
    } catch (err) {
      console.error('[FiguresExtractor] fetchAllResults error:', err);
    }
  }, [activeFileId]);

  useEffect(() => {
    fetchCatalog();
    fetchFiles().then((list) => {
      if (list && list.some((f) => f.has_result)) {
        fetchAllResults();
      }
    });
  }, [fetchCatalog, fetchFiles, fetchAllResults]);

  // Poll while any file is extracting
  const isAnyProcessing = files.some((f) => f.status === 'PROCESSING');

  useEffect(() => {
    if (!isAnyProcessing) return;
    let mounted = true;
    const poll = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/figures/files`);
        if (!res.ok || !mounted) return;
        const data = await res.json();
        const list: FiguresFileSummary[] = data.files || [];
        setFiles(list);
        onFilesCountChange?.(list.length);
        const curr = list.filter((f) => f.status === 'PROCESSING').length;
        if (prevProcessingRef.current > 0 && curr === 0) {
          if (list.some((f) => f.status === 'SUCCESS' || f.status === 'PARTIAL')) {
            confetti({ particleCount: 50, spread: 60, origin: { y: 0.6 } });
          }
          await fetchAllResults();
          const firstDone = list.find((f) => f.has_result);
          if (firstDone) setActiveFileId(firstDone.id);
          if (list.filter((f) => f.has_result).length > 1) {
            setViewMode('consolidated');
          }
        }
        prevProcessingRef.current = curr;
      } catch (err) {
        console.error('[FiguresExtractor] poll error:', err);
      }
    };
    const t = setTimeout(poll, 250);
    const interval = setInterval(poll, 750);
    return () => {
      mounted = false;
      clearTimeout(t);
      clearInterval(interval);
    };
  }, [isAnyProcessing, fetchAllResults, onFilesCountChange]);

  // Metric checklist helpers
  const groupedCatalog = useMemo(() => {
    const q = metricSearch.trim().toLowerCase();
    const map: Record<string, MetricCatalogItem[]> = {};
    for (const cat of CATEGORY_ORDER) map[cat] = [];
    for (const item of catalog) {
      if (q && !item.label.toLowerCase().includes(q) && !item.category.toLowerCase().includes(q)) {
        continue;
      }
      if (!map[item.category]) map[item.category] = [];
      map[item.category].push(item);
    }
    return map;
  }, [catalog, metricSearch]);

  const toggleMetric = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleSelectAll = () => {
    setSelectedIds(catalog.map((c) => c.id));
  };

  const handleClearAll = () => {
    setSelectedIds([]);
    setCustomMetrics([]);
  };

  const handleAddCustomMetric = () => {
    const trimmed = customInput.trim();
    if (!trimmed) return;
    if (customMetrics.some((m) => m.toLowerCase() === trimmed.toLowerCase())) {
      showToast(`"${trimmed}" is already in your custom metrics list.`, 'error');
      return;
    }
    setCustomMetrics((prev) => [...prev, trimmed]);
    setCustomInput('');
  };

  // File staging & upload
  const handleStageFiles = (fileList: FileList | File[]) => {
    const incoming: File[] = [];
    let skipped = 0;
    for (let i = 0; i < fileList.length; i++) {
      const f = fileList[i];
      if (f.name.toLowerCase().endsWith('.pdf')) incoming.push(f);
      else skipped++;
    }
    if (skipped > 0) showToast(`Skipped ${skipped} non-PDF file(s).`, 'error');
    if (incoming.length === 0) return;
    setStagedFiles((prev) => {
      const seen = new Set(prev.map((p) => `${p.name}_${p.size}`));
      return [...prev, ...incoming.filter((f) => !seen.has(`${f.name}_${f.size}`))];
    });
  };

  const uploadStagedFiles = async (): Promise<FiguresFileSummary[]> => {
    if (stagedFiles.length === 0 || isUploading) return [];
    setIsUploading(true);
    setUploadProgress(10);
    const fd = new FormData();
    stagedFiles.forEach((f) => fd.append('files', f));
    try {
      const uploaded = await new Promise<FiguresFileSummary[]>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', `${API_BASE}/api/figures/upload`);
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable) setUploadProgress(Math.max(10, Math.round((ev.loaded / ev.total) * 90)));
        };
        xhr.onload = () => {
          try {
            const json = JSON.parse(xhr.responseText);
            if (xhr.status >= 200 && xhr.status < 300) {
              setUploadProgress(100);
              resolve(json.uploaded || []);
            } else reject(new Error(json.detail || 'Upload failed.'));
          } catch {
            reject(new Error('Invalid server response.'));
          }
        };
        xhr.onerror = () => reject(new Error('Network error during upload.'));
        xhr.send(fd);
      });
      setStagedFiles([]);
      await fetchFiles();
      return uploaded;
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Upload failed.', 'error');
      return [];
    } finally {
      setIsUploading(false);
      setUploadProgress(0);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleExtractSelected = async () => {
    if (selectedIds.length === 0 && customMetrics.length === 0) {
      showToast('Select at least one financial metric or add a custom metric.', 'error');
      return;
    }

    let uploadedNow: FiguresFileSummary[] = [];
    if (stagedFiles.length > 0) {
      uploadedNow = await uploadStagedFiles();
      if (uploadedNow.length === 0 && files.length === 0) return;
    }

    const totalAvailable = files.length + uploadedNow.length;
    if (totalAvailable === 0) {
      showToast('Please upload at least one MCA PDF report first.', 'error');
      return;
    }

    const targetIds = uploadedNow.length > 0
      ? [...files.map((f) => f.id), ...uploadedNow.map((f) => f.id)]
      : files.map((f) => f.id);

    prevProcessingRef.current = Math.max(prevProcessingRef.current, targetIds.length);
    setFiles((prev) =>
      prev.map((f) => ({
        ...f,
        status: 'PROCESSING',
        status_label: 'Extracting...',
        progress: 5,
        stage_message: 'Queued for selective extraction...',
      }))
    );

    try {
      const res = await fetch(`${API_BASE}/api/figures/extract`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          file_ids: targetIds,
          selected_metrics: selectedIds,
          custom_metrics: customMetrics,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Extraction failed to start.');
      }
      showToast(
        `Extracting ${selectedIds.length + customMetrics.length} selected figure(s) from ${targetIds.length} PDF(s)...`,
        'success'
      );
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Failed to start extraction.', 'error');
      fetchFiles();
    }
  };

  const handleRemoveFile = async (fileId: string) => {
    try {
      await fetch(`${API_BASE}/api/figures/files/${fileId}`, { method: 'DELETE' });
      const nextFiles = files.filter((f) => f.id !== fileId);
      setFiles(nextFiles);
      setAllResults((prev) => prev.filter((r) => r.file_id !== fileId));
      onFilesCountChange?.(nextFiles.length);
      if (activeFileId === fileId) {
        setActiveFileId(nextFiles[0]?.id || null);
      }
    } catch (err) {
      console.error('[FiguresExtractor] remove error:', err);
    }
  };

  const handleClearFiles = async () => {
    try {
      await fetch(`${API_BASE}/api/figures/clear`, { method: 'DELETE' });
      setFiles([]);
      setStagedFiles([]);
      setAllResults([]);
      setActiveFileId(null);
      onFilesCountChange?.(0);
    } catch (err) {
      console.error('[FiguresExtractor] clear error:', err);
    }
  };

  // Manual inline cell edit persistence
  const commitEdit = async () => {
    if (!editingCell) return;
    const { fileId, metricId, fy } = editingCell;
    const targetRes = allResults.find((r) => r.file_id === fileId);
    if (!targetRes) {
      setEditingCell(null);
      return;
    }
    const prevMetric = targetRes.metrics.find((m) => m.metric_id === metricId);
    if (!prevMetric) {
      setEditingCell(null);
      return;
    }
    const prevCell = prevMetric.values[fy] || { raw: '', numeric: null, type: 'missing' as const };
    if (prevCell.raw === editingVal.trim()) {
      setEditingCell(null);
      return;
    }
    const nextCell = parseEditedFigure(editingVal, prevCell);
    const nextMetrics = targetRes.metrics.map((m) =>
      m.metric_id === metricId
        ? { ...m, values: { ...m.values, [fy]: nextCell }, edited: true }
        : m
    );
    setAllResults((prev) =>
      prev.map((r) => (r.file_id === fileId ? { ...r, metrics: nextMetrics } : r))
    );
    setEditingCell(null);
    setSaveState('saving');
    try {
      const res = await fetch(`${API_BASE}/api/figures/result/${fileId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ metrics: nextMetrics }),
      });
      if (!res.ok) throw new Error('Failed to save');
      setSaveState('saved');
      setTimeout(() => setSaveState((s) => (s === 'saved' ? 'idle' : s)), 2000);
    } catch {
      setSaveState('error');
      showToast('Failed to save edit to server.', 'error');
    }
  };

  // Copy helpers
  const copyText = async (txt: string, key: string) => {
    try {
      await navigator.clipboard.writeText(txt);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((k) => (k === key ? null : k)), 1500);
    } catch {
      showToast('Clipboard permission denied.', 'error');
    }
  };

  const handleCopyActiveTable = () => {
    if (viewMode === 'consolidated' && allResults.length > 0) {
      const headers = ['Company', 'Financial Year', ...consolidatedMetricLabels];
      const lines = [headers.join('\t')];
      for (const row of consolidatedRows) {
        lines.push([row.company, row.fy, ...consolidatedMetricLabels.map((ml) => row.values[ml]?.raw || 'Not Found')].join('\t'));
      }
      copyText(lines.join('\n'), 'copy-table');
      showToast('Copied consolidated table to clipboard.', 'success');
      return;
    }
    if (!activeResult) return;
    const cols = activeResult.columns.map((c) => c.label);
    const lines = [['Financial Metric', ...cols, 'Status', 'Source Page'].join('\t')];
    for (const m of activeResult.metrics) {
      lines.push([
        m.metric_label,
        ...cols.map((fy) => m.values[fy]?.raw || 'Not Found'),
        m.status_label,
        m.source_page ? `p.${m.source_page}` : '',
      ].join('\t'));
    }
    copyText(lines.join('\n'), 'copy-table');
    showToast(`Copied ${activeResult.metrics.length} selected metric(s) to clipboard.`, 'success');
  };

  const handleExport = async (type: 'excel' | 'pdf') => {
    if (allResults.length === 0) return;
    setExportingType(type);
    try {
      const ids = allResults.map((r) => r.file_id).filter(Boolean).join(',');
      const res = await fetch(`${API_BASE}/api/figures/export/${type}?file_ids=${encodeURIComponent(ids)}`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Export failed.');
      }
      const disp = res.headers.get('Content-Disposition') || '';
      const match = disp.match(/filename="?([^";]+)"?/i);
      const filename = match ? match[1] : `Doclear_Figures.${type === 'excel' ? 'xlsx' : 'pdf'}`;
      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
      }, 300);
      showToast(`Downloaded ${filename}`, 'success');
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Export failed.', 'error');
    } finally {
      setExportingType(null);
    }
  };

  const activeResult = useMemo(
    () => allResults.find((r) => r.file_id === activeFileId) || allResults[0] || null,
    [allResults, activeFileId]
  );

  // Build consolidated company-year comparison matrix
  const consolidatedMetricLabels = useMemo(() => {
    const labels: string[] = [];
    for (const res of allResults) {
      for (const m of res.metrics) {
        if (!labels.includes(m.metric_label)) labels.push(m.metric_label);
      }
    }
    return labels;
  }, [allResults]);

  const consolidatedRows = useMemo(() => {
    const rows: { company: string; fy: string; fileId: string; values: Record<string, FigureCellValue> }[] = [];
    for (const res of allResults) {
      const company = res.metadata.company_name || res.source_filename;
      const metricMap: Record<string, ExtractedFigureRow> = {};
      for (const m of res.metrics) metricMap[m.metric_label] = m;
      for (const col of res.columns) {
        const values: Record<string, FigureCellValue> = {};
        for (const ml of consolidatedMetricLabels) {
          values[ml] = metricMap[ml]?.values[col.label] || { raw: 'Not Found', numeric: null, type: 'missing' };
        }
        rows.push({ company, fy: col.label, fileId: res.file_id || '', values });
      }
    }
    return rows;
  }, [allResults, consolidatedMetricLabels]);

  const totalSelected = selectedIds.length + customMetrics.length;
  const totalPdfs = files.length + stagedFiles.length;

  return (
    <section className="page-container fin-page">
      {toast && (
        <div className={`fin-toast ${toast.type === 'success' ? 'is-success' : 'is-error'}`}>
          {toast.type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
          <span>{toast.msg}</span>
          <button type="button" onClick={() => setToast(null)}><X size={14} /></button>
        </div>
      )}

      {/* Hero */}
      <div className="fin-hero">
        <span className="badge fig-eyebrow-badge">
          Selective Multi-Statement Extraction • P&amp;L • Balance Sheet • Cash Flow • Notes
        </span>
        <h1 className="fin-page-title">
          <span className="brand-text-animated">Figures Extractor</span>
        </h1>
        <p className="fin-page-subtitle">
          Pick only the financial metrics you need — Revenue, EBITDA, PBT, PAT, Total Assets, Cash
          Flows, or custom items — across one or multiple MCA PDFs. Doclear searches every financial
          statement and highlights the exact source page for verification.
        </p>
      </div>

      {/* Step 1: PDF Upload */}
      <div
        className={`fin-upload-card border-beam-card ${isDragging ? 'is-dragging' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          if (e.dataTransfer.files) handleStageFiles(e.dataTransfer.files);
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,application/pdf"
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) handleStageFiles(e.target.files);
            e.target.value = '';
          }}
        />
        <div className="fin-dropzone" onClick={() => fileInputRef.current?.click()}>
          <div className="fin-dropzone-icon fig-accent-icon">
            <UploadCloud size={28} />
          </div>
          <div className="fin-dropzone-text">
            <h3>1. Drop one or multiple MCA financial PDFs here</h3>
            <p>
              Supports 300+ page reports • Multiple companies simultaneously • Standalone &amp;
              Consolidated
            </p>
          </div>
        </div>

        {/* Staged files */}
        {stagedFiles.length > 0 && (
          <div className="fin-file-chips">
            {stagedFiles.map((f, idx) => (
              <div key={`${f.name}_${f.size}_${idx}`} className="fin-staged-item">
                <FileText size={16} color="#a78bfa" />
                <div className="fin-staged-info">
                  <span className="fin-staged-name" title={f.name}>{f.name}</span>
                  <span className="fin-staged-size">{formatFileSize(f.size)}</span>
                </div>
                <span className="fin-staged-badge">Staged</span>
                {!isUploading && (
                  <button
                    type="button"
                    className="fin-icon-btn"
                    onClick={() => setStagedFiles((prev) => prev.filter((_, i) => i !== idx))}
                    title="Remove file"
                  >
                    <X size={14} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {isUploading && (
          <div className="fin-upload-progress">
            <div className="fin-upload-progress-meta">
              <span>Uploading PDF(s)...</span>
              <span>{uploadProgress}%</span>
            </div>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${uploadProgress}%` }} />
            </div>
          </div>
        )}

        {/* Uploaded queue compact cards */}
        {files.length > 0 && (
          <div className="fin-queue-grid">
            {files.map((file) => {
              const meta = STATUS_META[file.status] || STATUS_META.READY;
              return (
                <div
                  key={file.id}
                  onClick={() => file.has_result && setActiveFileId(file.id)}
                  className={`fin-queue-card ${activeFileId === file.id ? 'is-selected' : ''}`}
                >
                  <div className="fin-queue-card-top">
                    <div className="fin-queue-card-title">
                      <FileText size={15} color="#a78bfa" />
                      <span title={file.filename}>{file.filename}</span>
                    </div>
                    <button
                      type="button"
                      className="fin-icon-btn"
                      onClick={(e) => { e.stopPropagation(); handleRemoveFile(file.id); }}
                      title="Remove document"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                  <div className="fin-queue-card-meta">
                    <span>{file.size_formatted}</span>
                    <span>•</span>
                    <span>{file.page_count} pages</span>
                    {file.metrics_count > 0 && (
                      <>
                        <span>•</span>
                        <span>{file.found_count}/{file.metrics_count} found</span>
                      </>
                    )}
                  </div>
                  <div className="fin-queue-card-bottom">
                    <span className={`fin-status-badge ${meta.className}`}>{meta.icon}{meta.label}</span>
                  </div>
                  {file.status === 'PROCESSING' && (
                    <div className="fin-queue-progress">
                      <div className="fin-queue-progress-label">
                        <span>{file.stage_message}</span>
                        <span>{file.progress}%</span>
                      </div>
                      <div className="progress-track">
                        <div className="progress-fill progress-shimmer" style={{ width: `${Math.max(5, file.progress)}%` }} />
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        <div className="fin-upload-actions">
          <div className="fin-upload-actions-left">
            <button
              type="button"
              className="btn btn-secondary btn-roll"
              onClick={() => fileInputRef.current?.click()}
              disabled={isUploading}
            >
              <RollText text="Add PDFs" icon={<UploadCloud size={15} />} iconPosition="left" />
            </button>
            {(files.length > 0 || stagedFiles.length > 0) && (
              <button
                type="button"
                className="btn btn-danger-ghost btn-roll"
                onClick={handleClearFiles}
                disabled={isUploading || isAnyProcessing}
              >
                <RollText text="Clear Files" icon={<Trash2 size={14} />} iconPosition="left" />
              </button>
            )}
          </div>
          <span className="fin-section-hint">
            {totalPdfs} PDF(s) ready • Select metrics below and extract
          </span>
        </div>
      </div>

      {/* Step 2: Select Financial Figures to Extract */}
      <div className="fig-selector-card border-beam-card">
        <div className="fig-selector-header">
          <div>
            <div className="fin-metadata-eyebrow">Step 2 • Customizable Checklist</div>
            <h2 className="fig-selector-title">Select Financial Figures to Extract</h2>
          </div>

          <div className="fig-selector-controls">
            <span className="fig-selected-pill">{totalSelected} selected</span>
            <button type="button" className="fin-toolbar-btn" onClick={handleSelectAll}>
              Select All
            </button>
            <button type="button" className="fin-toolbar-btn" onClick={handleClearAll}>
              Clear All
            </button>
          </div>
        </div>

        {/* Search + Custom Metric Row */}
        <div className="fig-tools-row">
          <div className="fin-search-box">
            <Search size={15} />
            <input
              type="text"
              placeholder="Search financial metrics..."
              value={metricSearch}
              onChange={(e) => setMetricSearch(e.target.value)}
            />
            {metricSearch && (
              <button type="button" onClick={() => setMetricSearch('')}><X size={14} /></button>
            )}
          </div>

          <div className="fig-custom-add">
            <input
              type="text"
              placeholder="Custom metric (e.g. Royalty Expenses, R&D, Capex)"
              value={customInput}
              onChange={(e) => setCustomInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleAddCustomMetric();
                }
              }}
            />
            <button
              type="button"
              className="btn btn-secondary fig-add-btn"
              onClick={handleAddCustomMetric}
            >
              <Plus size={15} /> Add Custom Metric
            </button>
          </div>
        </div>

        {/* Active Custom Metrics Chips */}
        {customMetrics.length > 0 && (
          <div className="fig-custom-chips">
            <span className="fig-custom-chips-label">Custom Metrics:</span>
            {customMetrics.map((cm) => (
              <span key={cm} className="fig-custom-chip">
                {cm}
                <button
                  type="button"
                  onClick={() => setCustomMetrics((prev) => prev.filter((x) => x !== cm))}
                  aria-label={`Remove ${cm}`}
                >
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}

        {/* Categorized Metric Checkboxes */}
        <div className="fig-categories-grid">
          {CATEGORY_ORDER.map((category) => {
            const items = groupedCatalog[category] || [];
            if (items.length === 0) return null;
            return (
              <div key={category} className="fig-category-box">
                <h3 className="fig-category-title">{category}</h3>
                <div className="fig-checkbox-list">
                  {items.map((item) => {
                    const checked = selectedIds.includes(item.id);
                    return (
                      <label
                        key={item.id}
                        className={`fig-checkbox-item ${checked ? 'is-checked' : ''}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleMetric(item.id)}
                        />
                        <span className="fig-checkbox-label">{item.label}</span>
                        {item.is_derived_capable && (
                          <span className="fig-derived-hint" title="Uses reported value first; calculates transparently if components exist">
                            Auto
                          </span>
                        )}
                      </label>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>

        {/* Primary CTA */}
        <div className="fig-extract-footer">
          <div className="fig-extract-note">
            <Info size={14} color="#7dd3fc" />
            <span>
              Derived metrics (EBITDA, EBIT, margins, COGS) show reported values when available;
              otherwise they are clearly marked <strong>Calculated</strong> with the exact formula.
            </span>
          </div>
          <button
            type="button"
            className="btn btn-primary btn-glow-beam btn-roll fin-extract-cta"
            onClick={handleExtractSelected}
            disabled={isUploading || isAnyProcessing || totalSelected === 0 || totalPdfs === 0}
          >
            <RollText
              text={
                isAnyProcessing
                  ? 'Extracting Selected Figures...'
                  : `Extract Selected Figures (${totalSelected})`
              }
              icon={isAnyProcessing ? <Loader2 size={16} className="spin-slow" /> : <Play size={15} fill="currentColor" />}
              iconPosition="left"
            />
          </button>
        </div>
      </div>

      {/* Step 3: Extracted Results Workspace */}
      {allResults.length > 0 && (
        <div className="fin-results-wrapper">
          {/* Export & View Toggle Bar */}
          <div className="fin-export-bar">
            <div className="fin-export-bar-left">
              <h3 className="fin-table-heading">Extracted Financial Figures</h3>
              <span className="fin-table-sub">
                {allResults.length} company report(s) • Double-click any value to edit manually
                {saveState === 'saving' && ' • Saving...'}
                {saveState === 'saved' && ' • Saved!'}
              </span>
            </div>

            <div className="fin-export-buttons">
              {allResults.length > 1 && (
                <div className="fig-view-toggle">
                  <button
                    type="button"
                    className={viewMode === 'company' ? 'is-active' : ''}
                    onClick={() => setViewMode('company')}
                  >
                    <Building2 size={13} /> By Company
                  </button>
                  <button
                    type="button"
                    className={viewMode === 'consolidated' ? 'is-active' : ''}
                    onClick={() => setViewMode('consolidated')}
                  >
                    <Layers size={13} /> Consolidated
                  </button>
                </div>
              )}

              <button type="button" className="fin-toolbar-btn" onClick={handleCopyActiveTable}>
                {copiedKey === 'copy-table' ? <Check size={14} /> : <Copy size={14} />}
                <span>{copiedKey === 'copy-table' ? 'Copied!' : 'Copy Table'}</span>
              </button>

              <button
                type="button"
                className="btn btn-action btn-roll fin-export-btn"
                onClick={() => handleExport('excel')}
                disabled={exportingType !== null}
              >
                <RollText
                  text={exportingType === 'excel' ? 'Generating Excel...' : 'Export to Excel'}
                  icon={exportingType === 'excel' ? <Loader2 size={16} className="spin-slow" /> : <FileSpreadsheet size={16} />}
                  iconPosition="left"
                />
              </button>
              <button
                type="button"
                className="btn btn-primary btn-roll fin-export-btn"
                onClick={() => handleExport('pdf')}
                disabled={exportingType !== null}
              >
                <RollText
                  text={exportingType === 'pdf' ? 'Generating PDF...' : 'Export to PDF'}
                  icon={exportingType === 'pdf' ? <Loader2 size={16} className="spin-slow" /> : <FileDown size={16} />}
                  iconPosition="left"
                />
              </button>
            </div>
          </div>

          {/* Consolidated Multi-Company View */}
          {viewMode === 'consolidated' && allResults.length > 1 ? (
            <div className="fin-table-card">
              <div className="fin-table-scroll">
                <table className="fin-table">
                  <thead>
                    <tr>
                      <th className="fin-col-sticky" style={{ minWidth: '240px' }}>Company</th>
                      <th style={{ minWidth: '120px' }}>Financial Year</th>
                      {consolidatedMetricLabels.map((ml) => (
                        <th key={ml} className="fin-col-num">{ml}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {consolidatedRows.map((row, idx) => (
                      <tr key={`${row.fileId}-${row.fy}-${idx}`} className="fin-row">
                        <td className="fin-col-sticky" style={{ fontWeight: 600 }}>{row.company}</td>
                        <td style={{ fontFamily: 'var(--font-mono)', fontSize: '0.82rem' }}>{row.fy}</td>
                        {consolidatedMetricLabels.map((ml) => {
                          const c = row.values[ml];
                          const isNeg = typeof c?.numeric === 'number' && c.numeric < 0;
                          const isMiss = !c || c.type === 'missing';
                          return (
                            <td
                              key={ml}
                              className={`fin-col-num ${isNeg ? 'is-negative' : ''} ${isMiss ? 'fig-missing-cell' : ''}`}
                            >
                              {c?.raw || 'Not Found'}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            activeResult && (
              <>
                {/* Company Switcher Tabs if multiple reports */}
                {allResults.length > 1 && (
                  <div className="fig-company-tabs">
                    {allResults.map((res) => (
                      <button
                        key={res.file_id}
                        type="button"
                        className={`fig-company-tab ${res.file_id === activeResult.file_id ? 'is-active' : ''}`}
                        onClick={() => setActiveFileId(res.file_id || null)}
                      >
                        <Building2 size={13} />
                        <span>{res.metadata.company_name || res.source_filename}</span>
                      </button>
                    ))}
                  </div>
                )}

                {/* Document Metadata Strip */}
                <div className="fin-metadata-card">
                  <div className="fin-metadata-header">
                    <div>
                      <div className="fin-metadata-eyebrow">Company Financial Snapshot</div>
                      <h2 className="fin-company-name">
                        {activeResult.metadata.company_name || activeResult.source_filename}
                      </h2>
                    </div>
                    <div className={`fin-status-pill ${(STATUS_META[activeResult.status] || STATUS_META.PARTIAL).className}`}>
                      {(STATUS_META[activeResult.status] || STATUS_META.PARTIAL).icon}
                      <span>{activeResult.status_label}</span>
                    </div>
                  </div>
                  <div className="fin-metadata-grid">
                    <div className="fin-meta-item"><div><label>CIN</label><span className="mono">{activeResult.metadata.cin}</span></div></div>
                    <div className="fin-meta-item"><div><label>Report Type</label><span>{activeResult.metadata.report_type}</span></div></div>
                    <div className="fin-meta-item"><div><label>Currency / Unit</label><span>{activeResult.metadata.currency} • {activeResult.metadata.unit}</span></div></div>
                    <div className="fin-meta-item"><div><label>Source PDF</label><span className="mono">{activeResult.source_filename}</span></div></div>
                    <div className="fin-meta-item">
                      <div>
                        <label>Sections Found</label>
                        <span className="mono">
                          P&amp;L: {activeResult.detected_sections.pnl?.join(',') || '—'} | BS: {activeResult.detected_sections.balance_sheet?.join(',') || '—'} | CF: {activeResult.detected_sections.cash_flow?.join(',') || '—'}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Selected Metrics Results Table */}
                <div className="fin-table-card">
                  <div className="fin-table-scroll">
                    <table className="fin-table">
                      <thead>
                        <tr>
                          <th className="fin-col-sticky fin-col-particulars">Financial Particulars</th>
                          {activeResult.columns.map((c) => (
                            <th key={c.label} className="fin-col-num">{c.label}</th>
                          ))}
                          <th style={{ minWidth: '115px' }}>Type / Status</th>
                          <th style={{ minWidth: '210px' }}>Source Reference</th>
                        </tr>
                      </thead>
                      <tbody>
                        {activeResult.metrics.map((m) => {
                          const isCalc = m.status === 'CALCULATED';
                          const isMiss = m.status === 'NOT_FOUND';
                          const isRev = m.status === 'REVIEW';
                          const hasCandidates = (m.candidates || []).length > 0;
                          const isExpanded = expandedRowId === `${activeResult.file_id}-${m.metric_id}`;
                          const firstVal = activeResult.columns.map((c) => m.values[c.label]?.raw).find((v) => v && v !== 'Not Found') || '';

                          return (
                            <React.Fragment key={m.metric_id}>
                              <tr className={`fin-row ${isCalc ? 'fig-row-calc' : ''} ${isMiss ? 'fig-row-missing' : ''} ${isRev ? 'is-review' : ''}`}>
                                <td className="fin-col-sticky fin-col-particulars">
                                  <div className="fin-particular-cell" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: '3px' }}>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', width: '100%' }}>
                                      <span className="fin-label-text" style={{ fontWeight: 600 }}>{m.metric_label}</span>
                                      {m.is_custom && <span className="fig-tag-custom">Custom</span>}
                                      {m.edited && <span className="fin-edited-dot" title="Manually edited" />}
                                    </div>
                                    {m.formula && (
                                      <span className="fig-formula-line">
                                        <Calculator size={11} /> {m.formula}
                                      </span>
                                    )}
                                    {!m.formula && m.matched_label && m.matched_label.toLowerCase() !== m.metric_label.toLowerCase() && (
                                      <span className="fig-matched-sub">Matched: {m.matched_label}</span>
                                    )}
                                  </div>
                                </td>

                                {activeResult.columns.map((col) => {
                                  const fy = col.label;
                                  const cell = m.values[fy] || { raw: 'Not Found', numeric: null, type: 'missing' as const };
                                  const isEditing =
                                    editingCell?.fileId === activeResult.file_id &&
                                    editingCell?.metricId === m.metric_id &&
                                    editingCell?.fy === fy;
                                  const isNeg = typeof cell.numeric === 'number' && cell.numeric < 0;
                                  const cKey = `${activeResult.file_id}-${m.metric_id}-${fy}`;

                                  return (
                                    <td
                                      key={fy}
                                      className={`fin-col-num ${isNeg ? 'is-negative' : ''} ${cell.type === 'missing' ? 'fig-missing-cell' : ''}`}
                                      onDoubleClick={() => {
                                        if (!activeResult.file_id) return;
                                        setEditingCell({ fileId: activeResult.file_id, metricId: m.metric_id, fy });
                                        setEditingVal(cell.raw === 'Not Found' ? '' : cell.raw);
                                      }}
                                      title="Double-click to edit manually"
                                    >
                                      {isEditing ? (
                                        <input
                                          autoFocus
                                          className="fin-inline-input is-num"
                                          value={editingVal}
                                          onChange={(e) => setEditingVal(e.target.value)}
                                          onBlur={commitEdit}
                                          onKeyDown={(e) => {
                                            if (e.key === 'Enter') commitEdit();
                                            if (e.key === 'Escape') setEditingCell(null);
                                          }}
                                        />
                                      ) : (
                                        <div className="fin-num-cell-inner">
                                          <span className="fin-cell-value">{cell.raw || 'Not Found'}</span>
                                          {cell.raw && cell.raw !== 'Not Found' && (
                                            <button
                                              type="button"
                                              className="fin-cell-action"
                                              onClick={(e) => { e.stopPropagation(); copyText(cell.raw, cKey); }}
                                              title="Copy value"
                                            >
                                              {copiedKey === cKey ? <Check size={11} color="#10b981" /> : <Copy size={11} />}
                                            </button>
                                          )}
                                        </div>
                                      )}
                                    </td>
                                  );
                                })}

                                <td>
                                  <span className={`fig-status-tag ${m.status.toLowerCase()}`}>
                                    {m.status_label}
                                  </span>
                                </td>

                                <td>
                                  <div className="fig-source-cell">
                                    {m.source_page && activeResult.file_id ? (
                                      <>
                                        <div className="fig-source-text">
                                          <span>{m.source_section || 'Source'}</span>
                                        </div>
                                        <div className="fig-source-actions">
                                          <button
                                            type="button"
                                            className="fin-page-badge"
                                            onClick={() =>
                                              setSourceModal({
                                                fileId: activeResult.file_id as string,
                                                docName: activeResult.source_filename,
                                                pageNum: m.source_page as number,
                                                section: m.source_section,
                                                metricLabel: m.metric_label,
                                                matchedLabel: m.matched_label || m.metric_label,
                                                valueHint: firstVal,
                                                snippet: m.raw_snippet,
                                                formula: m.formula,
                                              })
                                            }
                                          >
                                            <Eye size={11} /> View Source (p.{m.source_page})
                                          </button>
                                          {hasCandidates && (
                                            <button
                                              type="button"
                                              className="fig-alt-btn"
                                              onClick={() =>
                                                setExpandedRowId(isExpanded ? null : `${activeResult.file_id}-${m.metric_id}`)
                                              }
                                            >
                                              {isExpanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                                              {m.candidates?.length} alt
                                            </button>
                                          )}
                                        </div>
                                      </>
                                    ) : (
                                      <span className="fin-page-empty">Not found in document</span>
                                    )}
                                  </div>
                                </td>
                              </tr>

                              {isExpanded && hasCandidates && (
                                <tr className="fig-candidates-row">
                                  <td colSpan={activeResult.columns.length + 3}>
                                    <div className="fig-candidates-box">
                                      <strong>Alternative matches found (for analyst review):</strong>
                                      <div className="fig-candidates-list">
                                        {m.candidates?.map((cand, ci) => (
                                          <div key={ci} className="fig-candidate-item">
                                            <span>{cand.label}</span>
                                            <span className="mono">{cand.section} (p.{cand.source_page})</span>
                                            <span className="mono">
                                              {activeResult.columns.map((c) => `${c.label}: ${cand.values[c.label] || '—'}`).join(' | ')}
                                            </span>
                                          </div>
                                        ))}
                                      </div>
                                    </div>
                                  </td>
                                </tr>
                              )}
                            </React.Fragment>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )
          )}
        </div>
      )}

      {/* Highlighted Source Verification Modal */}
      {sourceModal && (
        <div className="fin-modal-backdrop" onClick={() => setSourceModal(null)} role="dialog" aria-modal="true">
          <div className="fin-modal" onClick={(e) => e.stopPropagation()}>
            <div className="fin-modal-header">
              <div>
                <div className="fin-modal-eyebrow">
                  Source Verification • {sourceModal.docName} • {sourceModal.section} • Page {sourceModal.pageNum}
                </div>
                <h3>{sourceModal.metricLabel}</h3>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <a
                  href={`${API_BASE}/api/figures/preview/${sourceModal.fileId}/${sourceModal.pageNum}?q=${encodeURIComponent(sourceModal.matchedLabel)}&value=${encodeURIComponent(sourceModal.valueHint)}`}
                  target="_blank"
                  rel="noreferrer"
                  className="fin-toolbar-btn"
                  style={{ textDecoration: 'none' }}
                >
                  <ExternalLink size={13} /> Open Full Image
                </a>
                <button
                  type="button"
                  className="feature-drawer-close"
                  onClick={() => setSourceModal(null)}
                >
                  <X size={18} />
                </button>
              </div>
            </div>
            {(sourceModal.snippet || sourceModal.formula) && (
              <div className="fin-modal-snippet">
                <label>{sourceModal.formula ? 'Calculation Formula & Components' : 'Extracted Source Snippet'}</label>
                <code>{sourceModal.formula || sourceModal.snippet}</code>
              </div>
            )}
            <div className="fin-modal-img-wrap">
              <img
                src={`${API_BASE}/api/figures/preview/${sourceModal.fileId}/${sourceModal.pageNum}?q=${encodeURIComponent(sourceModal.matchedLabel)}&value=${encodeURIComponent(sourceModal.valueHint)}`}
                alt={`Highlighted source page ${sourceModal.pageNum}`}
              />
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
