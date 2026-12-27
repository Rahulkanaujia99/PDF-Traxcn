import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react';
import {
  UploadCloud,
  FileText,
  Trash2,
  Play,
  Search,
  Copy,
  Check,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Clock,
  ChevronDown,
  ChevronUp,
  Eye,
  X,
  FileSpreadsheet,
  FileDown,
  Edit3,
  Layers,
  Building2,
  Hash,
  Calendar,
  Briefcase,
  Coins,
  Scale,
  RefreshCw,
  ShieldCheck,
  AlertCircle,
  Loader2,
  ExternalLink,
} from 'lucide-react';
import confetti from 'canvas-confetti';
import { API_BASE } from '../config';
import { RollText } from './RollText';
import type {
  FinancialCell,
  FinancialExtractionResult,
  FinancialExtractionStatus,
  FinancialFileSummary,
  FinancialRow,
} from '../types/financial';

interface FinancialExtractorPageProps {
  onFilesCountChange?: (count: number) => void;
}

const formatFileSize = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

const STATUS_META: Record<
  FinancialExtractionStatus,
  { label: string; className: string; icon: React.ReactNode }
> = {
  READY: {
    label: 'Ready to Extract',
    className: 'fin-status-ready',
    icon: <Clock size={13} />,
  },
  PROCESSING: {
    label: 'Extracting...',
    className: 'fin-status-processing',
    icon: <Loader2 size={13} className="spin-slow" />,
  },
  SUCCESS: {
    label: 'Successfully Extracted',
    className: 'fin-status-success',
    icon: <CheckCircle2 size={13} />,
  },
  PARTIAL: {
    label: 'Partially Extracted',
    className: 'fin-status-partial',
    icon: <AlertTriangle size={13} />,
  },
  NEEDS_REVIEW: {
    label: 'Needs Review',
    className: 'fin-status-review',
    icon: <AlertCircle size={13} />,
  },
  FAILED: {
    label: 'Extraction Failed',
    className: 'fin-status-failed',
    icon: <XCircle size={13} />,
  },
};

function parseEditedValue(rawValue: string, previousCell: FinancialCell): FinancialCell {
  const trimmed = rawValue.trim();
  if (!trimmed) {
    return { ...previousCell, raw: '', numeric: null, type: 'blank', needs_review: false };
  }
  const low = trimmed.toLowerCase();
  if (['yes', 'no', 'true', 'false'].includes(low)) {
    return { ...previousCell, raw: trimmed, numeric: null, type: 'boolean', needs_review: false };
  }
  if (['-', '—', '–', 'nil', 'n/a'].includes(low)) {
    return { ...previousCell, raw: trimmed, numeric: null, type: 'nil', needs_review: false };
  }

  // Extract optional [unit] prefix like [INR/shares]
  let unit = previousCell.unit || null;
  let candidate = trimmed;
  const unitMatch = trimmed.match(/^\[([^\]]+)\]\s*(.+)$/);
  if (unitMatch) {
    unit = unitMatch[1].trim();
    candidate = unitMatch[2].trim();
  }

  const isPercent = candidate.endsWith('%');
  let numStr = candidate.replace(/%$/, '').replace(/,/g, '').replace(/\s+/g, '');
  let negative = false;
  if (numStr.startsWith('(') && numStr.endsWith(')')) {
    negative = true;
    numStr = numStr.slice(1, -1);
  }
  if (/^[+-]?\d+(?:\.\d+)?$/.test(numStr)) {
    const parsed = parseFloat(numStr) * (negative ? -1 : 1);
    return {
      raw: trimmed,
      numeric: Number.isFinite(parsed) ? parsed : null,
      unit,
      type: isPercent ? 'percent' : 'number',
      needs_review: false,
    };
  }
  return {
    raw: trimmed,
    numeric: null,
    unit: null,
    type: 'text',
    needs_review: false,
  };
}

function isNegativeCell(cell: FinancialCell): boolean {
  if (typeof cell.numeric === 'number' && cell.numeric < 0) return true;
  const t = (cell.raw || '').trim();
  return t.startsWith('-') || (t.startsWith('(') && t.endsWith(')'));
}

export const FinancialExtractorPage: React.FC<FinancialExtractorPageProps> = ({
  onFilesCountChange,
}) => {
  const [files, setFiles] = useState<FinancialFileSummary[]>([]);
  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [selectedFileId, setSelectedFileId] = useState<string | null>(null);
  const [activeResult, setActiveResult] = useState<FinancialExtractionResult | null>(null);
  const [isLoadingResult, setIsLoadingResult] = useState(false);

  // Table interaction states
  const [searchQuery, setSearchQuery] = useState('');
  const [showAbstractRows, setShowAbstractRows] = useState(true);
  const [showReviewOnly, setShowReviewOnly] = useState(false);
  const [showChecksPanel, setShowChecksPanel] = useState(false);
  const [editingCell, setEditingCell] = useState<{ rowId: string; colIdx: number } | null>(null);
  const [editingValue, setEditingValue] = useState('');
  const [editingLabelRowId, setEditingLabelRowId] = useState<string | null>(null);
  const [editingLabelValue, setEditingLabelValue] = useState('');
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [exportingType, setExportingType] = useState<'excel' | 'pdf' | null>(null);
  const [toast, setToast] = useState<{ type: 'error' | 'success'; msg: string } | null>(null);

  // Source page verification modal
  const [previewTarget, setPreviewTarget] = useState<{
    fileId: string;
    pageNum: number;
    label: string;
    snippet?: string;
    sourceTable?: string;
  } | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const prevProcessingRef = useRef<number>(0);

  const showToast = useCallback((msg: string, type: 'error' | 'success' = 'error') => {
    setToast({ type, msg });
    setTimeout(() => {
      setToast((prev) => (prev && prev.msg === msg ? null : prev));
    }, 4500);
  }, []);

  const fetchFiles = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/financial/files`);
      if (!res.ok) return;
      const data = await res.json();
      const list: FinancialFileSummary[] = data.files || [];
      setFiles(list);
      onFilesCountChange?.(list.length);
      return list;
    } catch (err) {
      console.error('[FinancialExtractor] fetchFiles error:', err);
    }
    return undefined;
  }, [onFilesCountChange]);

  const fetchResult = useCallback(async (fileId: string) => {
    setIsLoadingResult(true);
    try {
      const res = await fetch(`${API_BASE}/api/financial/result/${fileId}`);
      if (!res.ok) {
        setActiveResult(null);
        return;
      }
      const data = await res.json();
      setActiveResult(data.result || null);
    } catch (err) {
      console.error('[FinancialExtractor] fetchResult error:', err);
      setActiveResult(null);
    } finally {
      setIsLoadingResult(false);
    }
  }, []);

  // Initial load
  useEffect(() => {
    (async () => {
      const list = await fetchFiles();
      if (list && list.length > 0) {
        const preferred = list.find((f) => f.has_result) || list[0];
        setSelectedFileId(preferred.id);
        if (preferred.has_result) {
          fetchResult(preferred.id);
        }
      }
    })();
  }, [fetchFiles, fetchResult]);

  // Poll while any file is extracting
  const isAnyProcessing = files.some((f) => f.status === 'PROCESSING');

  useEffect(() => {
    if (!isAnyProcessing) return;
    let active = true;

    const poll = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/financial/files`);
        if (!res.ok || !active) return;
        const data = await res.json();
        const list: FinancialFileSummary[] = data.files || [];
        setFiles(list);
        onFilesCountChange?.(list.length);

        const currProc = list.filter((f) => f.status === 'PROCESSING').length;
        if (prevProcessingRef.current > 0 && currProc === 0) {
          const anySuccess = list.some((f) => f.status === 'SUCCESS');
          if (anySuccess) {
            confetti({ particleCount: 55, spread: 65, origin: { y: 0.6 } });
          }
          // Auto-load newly finished selected result (or first completed file)
          const currentSelected = list.find((f) => f.id === selectedFileId);
          if (currentSelected && currentSelected.has_result) {
            fetchResult(currentSelected.id);
          } else {
            const firstDone = list.find((f) => f.has_result);
            if (firstDone) {
              setSelectedFileId(firstDone.id);
              fetchResult(firstDone.id);
            }
          }
        }
        prevProcessingRef.current = currProc;
      } catch (err) {
        console.error('[FinancialExtractor] poll error:', err);
      }
    };

    const t = setTimeout(poll, 250);
    const interval = setInterval(poll, 750);
    return () => {
      active = false;
      clearTimeout(t);
      clearInterval(interval);
    };
  }, [isAnyProcessing, selectedFileId, fetchResult, onFilesCountChange]);

  // Stage files (supports adding multiple files across drops)
  const handleStageFiles = (fileList: FileList | File[]) => {
    if (!fileList || fileList.length === 0) return;
    const incoming: File[] = [];
    let invalidCount = 0;

    for (let i = 0; i < fileList.length; i++) {
      const f = fileList[i];
      if (f.name.toLowerCase().endsWith('.pdf')) {
        incoming.push(f);
      } else {
        invalidCount++;
      }
    }

    if (invalidCount > 0) {
      showToast(`Skipped ${invalidCount} non-PDF file(s). Please upload .pdf files only.`, 'error');
    }
    if (incoming.length === 0) return;

    setStagedFiles((prev) => {
      const existingKeys = new Set(prev.map((p) => `${p.name}_${p.size}`));
      const unique = incoming.filter((f) => !existingKeys.has(`${f.name}_${f.size}`));
      return [...prev, ...unique];
    });
  };

  const removeStagedFile = (index: number) => {
    setStagedFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const uploadStagedFiles = async (autoExtract = false): Promise<FinancialFileSummary[]> => {
    if (stagedFiles.length === 0 || isUploading) return [];
    setIsUploading(true);
    setUploadProgress(8);

    const formData = new FormData();
    stagedFiles.forEach((f) => formData.append('files', f));

    try {
      const uploaded = await new Promise<FinancialFileSummary[]>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', `${API_BASE}/api/financial/upload`);

        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable) {
            setUploadProgress(Math.max(10, Math.round((ev.loaded / ev.total) * 90)));
          }
        };

        xhr.onload = () => {
          try {
            const json = JSON.parse(xhr.responseText);
            if (xhr.status >= 200 && xhr.status < 300) {
              setUploadProgress(100);
              resolve(json.uploaded || []);
            } else {
              reject(new Error(json.detail || json.error || 'Upload failed.'));
            }
          } catch {
            reject(new Error('Invalid server response during upload.'));
          }
        };

        xhr.onerror = () => reject(new Error('Network error while uploading PDF(s).'));
        xhr.send(formData);
      });

      setStagedFiles([]);
      const updatedList = await fetchFiles();
      const chosenId = uploaded[0]?.id || updatedList?.[0]?.id || null;
      if (chosenId) setSelectedFileId(chosenId);
      showToast(`Uploaded ${uploaded.length} PDF file(s) successfully.`, 'success');

      if (autoExtract && uploaded.length > 0) {
        for (const f of uploaded) {
          await handleExtractSingle(f.id, true);
        }
      }
      return uploaded;
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to upload PDF(s).';
      showToast(message, 'error');
      return [];
    } finally {
      setIsUploading(false);
      setUploadProgress(0);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleExtractSingle = async (fileId: string, silent = false) => {
    setFiles((prev) =>
      prev.map((f) =>
        f.id === fileId
          ? {
              ...f,
              status: 'PROCESSING',
              status_label: 'Extracting...',
              progress: 5,
              stage_message: 'Starting extraction...',
              error_message: null,
            }
          : f
      )
    );
    prevProcessingRef.current = Math.max(prevProcessingRef.current, 1);
    setSelectedFileId(fileId);

    try {
      const res = await fetch(`${API_BASE}/api/financial/extract/${fileId}`, { method: 'POST' });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to start extraction.');
      }
      if (!silent) {
        showToast('Extraction started — scanning document for Statement of Profit and Loss.', 'success');
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to start extraction.';
      showToast(message, 'error');
      fetchFiles();
    }
  };

  const handleExtractAllOrStaged = async () => {
    // If files are staged but not uploaded yet, upload and extract immediately
    if (stagedFiles.length > 0) {
      await uploadStagedFiles(true);
      return;
    }
    const eligible = files.filter((f) =>
      ['READY', 'FAILED', 'PARTIAL', 'NEEDS_REVIEW'].includes(f.status)
    );
    if (eligible.length === 0) return;

    setFiles((prev) =>
      prev.map((f) =>
        ['READY', 'FAILED', 'PARTIAL', 'NEEDS_REVIEW'].includes(f.status)
          ? {
              ...f,
              status: 'PROCESSING',
              status_label: 'Extracting...',
              progress: 5,
              stage_message: 'Queued for extraction...',
              error_message: null,
            }
          : f
      )
    );
    prevProcessingRef.current = Math.max(prevProcessingRef.current, eligible.length);

    try {
      const res = await fetch(`${API_BASE}/api/financial/extract-all`, { method: 'POST' });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Batch extraction failed to start.');
      }
      showToast(`Extracting Statement of Profit and Loss from ${eligible.length} PDF(s).`, 'success');
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Batch extraction error.';
      showToast(message, 'error');
      fetchFiles();
    }
  };

  const handleRemoveUploadedFile = async (fileId: string) => {
    try {
      const res = await fetch(`${API_BASE}/api/financial/files/${fileId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Failed to remove file.');
      const nextFiles = files.filter((f) => f.id !== fileId);
      setFiles(nextFiles);
      onFilesCountChange?.(nextFiles.length);
      if (selectedFileId === fileId) {
        const nextSelected = nextFiles.find((f) => f.has_result) || nextFiles[0] || null;
        setSelectedFileId(nextSelected ? nextSelected.id : null);
        if (nextSelected && nextSelected.has_result) {
          fetchResult(nextSelected.id);
        } else {
          setActiveResult(null);
        }
      }
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Could not remove file.', 'error');
    }
  };

  const handleClearAllFiles = async () => {
    try {
      await fetch(`${API_BASE}/api/financial/clear`, { method: 'DELETE' });
      setFiles([]);
      setStagedFiles([]);
      setSelectedFileId(null);
      setActiveResult(null);
      onFilesCountChange?.(0);
    } catch (err) {
      console.error('[FinancialExtractor] clear error:', err);
    }
  };

  const handleSelectFile = (file: FinancialFileSummary) => {
    setSelectedFileId(file.id);
    setEditingCell(null);
    setEditingLabelRowId(null);
    setSearchQuery('');
    if (file.has_result) {
      fetchResult(file.id);
    } else {
      setActiveResult(null);
    }
  };

  // Persist manual edits to backend so Excel & PDF exports reflect them
  const persistEdits = async (fileId: string, updatedRows: FinancialRow[]) => {
    setSaveState('saving');
    try {
      const res = await fetch(`${API_BASE}/api/financial/result/${fileId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rows: updatedRows }),
      });
      if (!res.ok) throw new Error('Failed to save edit.');
      const data = await res.json();
      if (data.result) setActiveResult(data.result);
      setSaveState('saved');
      setTimeout(() => setSaveState((s) => (s === 'saved' ? 'idle' : s)), 2200);
    } catch (err) {
      console.error('[FinancialExtractor] save edit error:', err);
      setSaveState('error');
      showToast('Failed to save manual edit to server.', 'error');
    }
  };

  const commitCellEdit = () => {
    if (!editingCell || !activeResult || !selectedFileId) {
      setEditingCell(null);
      return;
    }
    const { rowId, colIdx } = editingCell;
    const targetRow = activeResult.rows.find((r) => r.id === rowId);
    if (!targetRow) {
      setEditingCell(null);
      return;
    }
    const oldCell = targetRow.cells[colIdx];
    if (oldCell && oldCell.raw === editingValue.trim()) {
      setEditingCell(null);
      return;
    }

    const updatedCell = parseEditedValue(editingValue, oldCell);
    const updatedRows = activeResult.rows.map((r) => {
      if (r.id !== rowId) return r;
      const nextCells = [...r.cells];
      nextCells[colIdx] = updatedCell;
      return { ...r, cells: nextCells, edited: true, needs_review: false };
    });
    setActiveResult({ ...activeResult, rows: updatedRows });
    setEditingCell(null);
    persistEdits(selectedFileId, updatedRows);
  };

  const commitLabelEdit = () => {
    if (!editingLabelRowId || !activeResult || !selectedFileId) {
      setEditingLabelRowId(null);
      return;
    }
    const trimmed = editingLabelValue.trim();
    const targetRow = activeResult.rows.find((r) => r.id === editingLabelRowId);
    if (!trimmed || !targetRow || targetRow.label === trimmed) {
      setEditingLabelRowId(null);
      return;
    }
    const updatedRows = activeResult.rows.map((r) =>
      r.id === editingLabelRowId ? { ...r, label: trimmed, edited: true } : r
    );
    setActiveResult({ ...activeResult, rows: updatedRows });
    setEditingLabelRowId(null);
    persistEdits(selectedFileId, updatedRows);
  };

  // Copy single cell or complete table (TSV for instant Excel paste)
  const copyText = async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((k) => (k === key ? null : k)), 1600);
    } catch {
      showToast('Clipboard access denied by browser.', 'error');
    }
  };

  const handleCopyCompleteTable = () => {
    if (!activeResult) return;
    const header = [
      'Financial Particulars',
      ...activeResult.columns.map((c) => c.label),
      'Source Page',
    ].join('\t');
    const body = activeResult.rows.map((r) => {
      const indent = '  '.repeat(r.indent_level || 0);
      return [
        `${indent}${r.label}`,
        ...r.cells.map((c) => c.raw || ''),
        r.source_page ? `p.${r.source_page}` : '',
      ].join('\t');
    });
    copyText([header, ...body].join('\n'), 'full-table');
    showToast(`Copied all ${activeResult.rows.length} rows to clipboard (Excel-ready).`, 'success');
  };

  // Export Excel / PDF (always exports ALL extracted rows from backend)
  const handleExport = async (type: 'excel' | 'pdf') => {
    if (!selectedFileId || !activeResult) return;
    setExportingType(type);
    try {
      const res = await fetch(`${API_BASE}/api/financial/export/${selectedFileId}/${type}`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Failed to generate ${type.toUpperCase()} export.`);
      }
      const disposition = res.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const ext = type === 'excel' ? 'xlsx' : 'pdf';
      const fallbackName = `${activeResult.source_filename.replace(/\.pdf$/i, '')}_PnL.${ext}`;
      const filename = match ? match[1] : fallbackName;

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
      showToast(err instanceof Error ? err.message : `Export failed.`, 'error');
    } finally {
      setExportingType(null);
    }
  };

  // Filtered rows for on-screen display
  const filteredRows = useMemo(() => {
    if (!activeResult) return [];
    const q = searchQuery.trim().toLowerCase();
    return activeResult.rows.filter((row) => {
      if (!showAbstractRows && row.row_type === 'abstract') return false;
      if (showReviewOnly && !row.needs_review) return false;
      if (q) {
        const hay = `${row.label} ${row.parent_section} ${row.cells.map((c) => c.raw).join(' ')}`.toLowerCase();
        return hay.includes(q);
      }
      return true;
    });
  }, [activeResult, searchQuery, showAbstractRows, showReviewOnly]);

  const selectedFile = files.find((f) => f.id === selectedFileId) || null;
  const readyCount = files.filter((f) =>
    ['READY', 'FAILED', 'PARTIAL', 'NEEDS_REVIEW'].includes(f.status)
  ).length;
  const canExtract = stagedFiles.length > 0 || readyCount > 0;
  const checks = activeResult?.validation?.checks || [];
  const passedChecks = checks.filter((c) => c.status === 'PASS').length;
  const warnings = activeResult?.validation?.warnings || [];

  return (
    <section className="page-container fin-page">
      {/* Inline toast */}
      {toast && (
        <div className={`fin-toast ${toast.type === 'success' ? 'is-success' : 'is-error'}`}>
          {toast.type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
          <span>{toast.msg}</span>
          <button type="button" onClick={() => setToast(null)} aria-label="Dismiss notification">
            <X size={14} />
          </button>
        </div>
      )}

      {/* Hero Heading */}
      <div className="fin-hero">
        <span className="badge fin-eyebrow-badge">
          Statement of Profit &amp; Loss • Multi-Strategy Engine
        </span>
        <h1 className="fin-page-title">
          <span className="brand-text-animated">Financial Extractor</span>
        </h1>
        <p className="fin-page-subtitle">
          Upload one or multiple MCA financial report PDFs. Doclear automatically locates the
          Statement of Profit and Loss across hundreds of pages, extracts every financial line item,
          preserves hierarchy and negative values, and exports to Excel or PDF.
        </p>
      </div>

      {/* Upload & Queue Control Card */}
      <div
        className={`fin-upload-card border-beam-card ${isDragging ? 'is-dragging' : ''}`}
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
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
          <div className="fin-dropzone-icon">
            <UploadCloud size={28} />
          </div>
          <div className="fin-dropzone-text">
            <h3>Drop MCA financial report PDFs here, or click to browse</h3>
            <p>
              Supports single or batch uploads • Large reports (300+ pages) • XBRL &amp; generic
              layouts • Standalone &amp; Consolidated
            </p>
          </div>
        </div>

        {/* Staged files before upload */}
        {stagedFiles.length > 0 && (
          <div className="fin-staged-list">
            <div className="fin-staged-header">
              <span>{stagedFiles.length} file(s) staged for upload</span>
              <button
                type="button"
                className="fin-link-btn"
                onClick={() => setStagedFiles([])}
                disabled={isUploading}
              >
                Clear staged
              </button>
            </div>
            <div className="fin-file-chips">
              {stagedFiles.map((f, idx) => (
                <div key={`${f.name}-${f.size}-${idx}`} className="fin-staged-item">
                  <FileText size={16} color="#38bdf8" />
                  <div className="fin-staged-info">
                    <span className="fin-staged-name" title={f.name}>
                      {f.name}
                    </span>
                    <span className="fin-staged-size">{formatFileSize(f.size)}</span>
                  </div>
                  <span className="fin-staged-badge">Staged</span>
                  {!isUploading && (
                    <button
                      type="button"
                      onClick={() => removeStagedFile(idx)}
                      className="fin-icon-btn"
                      title="Remove file before processing"
                    >
                      <X size={14} />
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Upload progress bar */}
        {isUploading && (
          <div className="fin-upload-progress">
            <div className="fin-upload-progress-meta">
              <span>Uploading PDF(s) to isolated workspace...</span>
              <span>{uploadProgress}%</span>
            </div>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${uploadProgress}%` }} />
            </div>
          </div>
        )}

        {/* Action Buttons Row */}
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
            {stagedFiles.length > 0 && (
              <button
                type="button"
                className="btn btn-secondary btn-roll"
                onClick={() => uploadStagedFiles(false)}
                disabled={isUploading}
              >
                <RollText text="Upload Only" icon={<Layers size={15} />} iconPosition="left" />
              </button>
            )}
            {files.length > 0 && (
              <button
                type="button"
                className="btn btn-danger-ghost btn-roll"
                onClick={handleClearAllFiles}
                disabled={isUploading}
              >
                <RollText text="Clear All" icon={<Trash2 size={14} />} iconPosition="left" />
              </button>
            )}
          </div>

          <button
            type="button"
            className="btn btn-primary btn-glow-beam btn-roll fin-extract-cta"
            onClick={handleExtractAllOrStaged}
            disabled={!canExtract || isUploading || isAnyProcessing}
          >
            <RollText
              text={
                isAnyProcessing
                  ? 'Extracting Financial Data...'
                  : stagedFiles.length > 0
                  ? `Upload & Extract Financial Data (${stagedFiles.length})`
                  : 'Extract Financial Data'
              }
              icon={
                isAnyProcessing ? (
                  <Loader2 size={16} className="spin-slow" />
                ) : (
                  <Play size={15} fill="currentColor" />
                )
              }
              iconPosition="left"
            />
          </button>
        </div>
      </div>

      {/* Uploaded Files Queue */}
      {files.length > 0 && (
        <div className="fin-queue-section">
          <div className="fin-section-heading">
            <h2>Uploaded Reports ({files.length})</h2>
            <span className="fin-section-hint">Click any report to view or edit its extracted table</span>
          </div>
          <div className="fin-queue-grid">
            {files.map((file) => {
              const meta = STATUS_META[file.status] || STATUS_META.READY;
              const isSelected = file.id === selectedFileId;
              return (
                <div
                  key={file.id}
                  onClick={() => handleSelectFile(file)}
                  className={`fin-queue-card ${isSelected ? 'is-selected' : ''}`}
                >
                  <div className="fin-queue-card-top">
                    <div className="fin-queue-card-title">
                      <FileText size={16} color={isSelected ? '#38bdf8' : '#7094ff'} />
                      <span title={file.filename}>{file.filename}</span>
                    </div>
                    <button
                      type="button"
                      className="fin-icon-btn"
                      title="Remove file"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleRemoveUploadedFile(file.id);
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>

                  <div className="fin-queue-card-meta">
                    <span>{file.size_formatted}</span>
                    <span>•</span>
                    <span>{file.page_count} pages</span>
                    {file.row_count > 0 && (
                      <>
                        <span>•</span>
                        <span>{file.row_count} rows</span>
                      </>
                    )}
                    {file.detected_pages && file.detected_pages.length > 0 && (
                      <>
                        <span>•</span>
                        <span>p.{file.detected_pages.join(', ')}</span>
                      </>
                    )}
                  </div>

                  <div className="fin-queue-card-bottom">
                    <span className={`fin-status-badge ${meta.className}`}>
                      {meta.icon}
                      {meta.label}
                    </span>

                    {file.status !== 'PROCESSING' && (
                      <button
                        type="button"
                        className="fin-mini-action"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleExtractSingle(file.id);
                        }}
                      >
                        {file.has_result ? (
                          <>
                            <RefreshCw size={12} /> Re-extract
                          </>
                        ) : (
                          <>
                            <Play size={12} /> Extract
                          </>
                        )}
                      </button>
                    )}
                  </div>

                  {file.status === 'PROCESSING' && (
                    <div className="fin-queue-progress">
                      <div className="fin-queue-progress-label">
                        <span>{file.stage_message || 'Scanning PDF...'}</span>
                        <span>{file.progress}%</span>
                      </div>
                      <div className="progress-track">
                        <div
                          className="progress-fill progress-shimmer"
                          style={{ width: `${Math.max(5, file.progress)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {file.error_message && file.status === 'FAILED' && (
                    <p className="fin-queue-error">{file.error_message}</p>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Loading Result Skeleton */}
      {isLoadingResult && (
        <div className="fin-empty-card">
          <Loader2 size={28} className="spin-slow" color="#38bdf8" />
          <p>Loading extracted financial statement...</p>
        </div>
      )}

      {/* Selected file is FAILED */}
      {!isLoadingResult && selectedFile && selectedFile.status === 'FAILED' && !activeResult?.rows?.length && (
        <div className="fin-empty-card is-error">
          <XCircle size={36} color="#ef4444" />
          <h3>Extraction Failed</h3>
          <p>
            {selectedFile.error_message ||
              'Could not locate or parse the Statement of Profit and Loss in this PDF.'}
          </p>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => handleExtractSingle(selectedFile.id)}
          >
            <RefreshCw size={15} /> Retry Extraction
          </button>
        </div>
      )}

      {/* Main Extracted Results Workspace */}
      {!isLoadingResult && activeResult && activeResult.rows.length > 0 && (
        <div className="fin-results-wrapper">
          {/* Document Information + Extraction Status Banner */}
          <div className="fin-metadata-card border-beam-card">
            <div className="fin-metadata-header">
              <div>
                <div className="fin-metadata-eyebrow">Document Information</div>
                <h2 className="fin-company-name">
                  {activeResult.metadata.company_name || 'Company Name Not Specified'}
                </h2>
              </div>

              {/* Separate Extraction Status Indicator */}
              <div className="fin-status-cluster">
                <div
                  className={`fin-status-pill ${
                    (STATUS_META[activeResult.status] || STATUS_META.NEEDS_REVIEW).className
                  }`}
                >
                  {(STATUS_META[activeResult.status] || STATUS_META.NEEDS_REVIEW).icon}
                  <span>{activeResult.status_label}</span>
                </div>
                {saveState === 'saving' && (
                  <span className="fin-save-indicator">
                    <Loader2 size={12} className="spin-slow" /> Saving edit...
                  </span>
                )}
                {saveState === 'saved' && (
                  <span className="fin-save-indicator is-saved">
                    <Check size={12} /> Edits saved
                  </span>
                )}
                {saveState === 'error' && (
                  <span className="fin-save-indicator is-error">
                    <AlertCircle size={12} /> Save failed
                  </span>
                )}
              </div>
            </div>

            <div className="fin-metadata-grid">
              <div className="fin-meta-item">
                <Building2 size={14} />
                <div>
                  <label>Company Name</label>
                  <span>{activeResult.metadata.company_name || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item">
                <Hash size={14} />
                <div>
                  <label>CIN</label>
                  <span className="mono">{activeResult.metadata.cin || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item">
                <Calendar size={14} />
                <div>
                  <label>Financial Year</label>
                  <span>{activeResult.metadata.financial_year || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item">
                <Briefcase size={14} />
                <div>
                  <label>Statement Type</label>
                  <span>{activeResult.metadata.report_type || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item">
                <Coins size={14} />
                <div>
                  <label>Currency</label>
                  <span>{activeResult.metadata.currency || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item">
                <Scale size={14} />
                <div>
                  <label>Reporting Unit</label>
                  <span>{activeResult.metadata.unit || 'Not Specified'}</span>
                </div>
              </div>
              <div className="fin-meta-item fin-meta-wide">
                <FileText size={14} />
                <div>
                  <label>Source PDF Name</label>
                  <span className="mono">{activeResult.metadata.source_filename}</span>
                </div>
              </div>
            </div>

            {/* Summary KPIs */}
            <div className="fin-summary-strip">
              <div className="fin-kpi">
                <span className="fin-kpi-val">{activeResult.summary.total_rows}</span>
                <span className="fin-kpi-lbl">Total Rows</span>
              </div>
              <div className="fin-kpi">
                <span className="fin-kpi-val">{activeResult.summary.numeric_rows}</span>
                <span className="fin-kpi-lbl">Numeric Items</span>
              </div>
              <div className="fin-kpi">
                <span className="fin-kpi-val">{activeResult.summary.column_count}</span>
                <span className="fin-kpi-lbl">Year Columns</span>
              </div>
              <div className="fin-kpi">
                <span className="fin-kpi-val">
                  p.{activeResult.detected_pages.join(', ') || '—'}
                </span>
                <span className="fin-kpi-lbl">Source Page(s)</span>
              </div>
              <div className="fin-kpi">
                <span
                  className={`fin-kpi-val ${
                    passedChecks === checks.length && checks.length > 0 ? 'is-emerald' : ''
                  }`}
                >
                  {checks.length > 0 ? `${passedChecks}/${checks.length}` : '—'}
                </span>
                <span className="fin-kpi-lbl">Math Checks</span>
              </div>
              {activeResult.summary.review_rows > 0 && (
                <div className="fin-kpi">
                  <span className="fin-kpi-val is-amber">
                    {activeResult.summary.review_rows}
                  </span>
                  <span className="fin-kpi-lbl">Needs Review</span>
                </div>
              )}
              <div className="fin-kpi">
                <span className="fin-kpi-val fin-method-tag">
                  {(activeResult.extraction_methods || ['auto']).join(' + ')}
                </span>
                <span className="fin-kpi-lbl">Engine Used</span>
              </div>
            </div>
          </div>

          {/* Prominent Export Buttons Above Table */}
          <div className="fin-export-bar">
            <div className="fin-export-bar-left">
              <h3 className="fin-table-heading">Statement of Profit and Loss</h3>
              <span className="fin-table-sub">
                Showing {filteredRows.length} of {activeResult.rows.length} extracted line items •
                Double-click any cell or label to edit manually
              </span>
            </div>
            <div className="fin-export-buttons">
              <button
                type="button"
                className="btn btn-action btn-roll fin-export-btn"
                onClick={() => handleExport('excel')}
                disabled={exportingType !== null}
              >
                <RollText
                  text={exportingType === 'excel' ? 'Generating Excel...' : 'Export to Excel'}
                  icon={
                    exportingType === 'excel' ? (
                      <Loader2 size={16} className="spin-slow" />
                    ) : (
                      <FileSpreadsheet size={16} />
                    )
                  }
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
                  icon={
                    exportingType === 'pdf' ? (
                      <Loader2 size={16} className="spin-slow" />
                    ) : (
                      <FileDown size={16} />
                    )
                  }
                  iconPosition="left"
                />
              </button>
            </div>
          </div>

          {/* Toolbar: Search, Filters, Copy Table, Validation Toggle */}
          <div className="fin-toolbar">
            <div className="fin-search-box">
              <Search size={15} />
              <input
                type="text"
                placeholder="Search financial line item, section, or value..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button type="button" onClick={() => setSearchQuery('')} aria-label="Clear search">
                  <X size={14} />
                </button>
              )}
            </div>

            <div className="fin-toolbar-controls">
              <label className="fin-toggle-chip">
                <input
                  type="checkbox"
                  checked={showAbstractRows}
                  onChange={(e) => setShowAbstractRows(e.target.checked)}
                />
                <span>Show Abstract Headings</span>
              </label>

              <label className="fin-toggle-chip">
                <input
                  type="checkbox"
                  checked={showReviewOnly}
                  onChange={(e) => setShowReviewOnly(e.target.checked)}
                />
                <span>Needs Review Only</span>
              </label>

              <button
                type="button"
                className="fin-toolbar-btn"
                onClick={handleCopyCompleteTable}
                title="Copy full table as tab-separated values for Excel"
              >
                {copiedKey === 'full-table' ? <Check size={14} /> : <Copy size={14} />}
                <span>{copiedKey === 'full-table' ? 'Copied!' : 'Copy Table'}</span>
              </button>

              {(checks.length > 0 || warnings.length > 0) && (
                <button
                  type="button"
                  className={`fin-toolbar-btn ${showChecksPanel ? 'is-active' : ''}`}
                  onClick={() => setShowChecksPanel((v) => !v)}
                >
                  <ShieldCheck size={14} />
                  <span>
                    Validation ({passedChecks}/{checks.length})
                  </span>
                  {showChecksPanel ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                </button>
              )}
            </div>
          </div>

          {/* Collapsible Arithmetic Validation Checks Panel */}
          {showChecksPanel && (
            <div className="fin-checks-panel">
              {warnings.length > 0 && (
                <div className="fin-warnings-list">
                  {warnings.map((w, i) => (
                    <div key={i} className="fin-warning-row">
                      <AlertTriangle size={14} />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}
              <div className="fin-checks-grid">
                {checks.map((chk, i) => (
                  <div
                    key={i}
                    className={`fin-check-card ${
                      chk.status === 'PASS' ? 'is-pass' : chk.status === 'WARN' ? 'is-warn' : ''
                    }`}
                  >
                    <div className="fin-check-top">
                      <span className="fin-check-name">{chk.name}</span>
                      <span className="fin-check-status">{chk.status}</span>
                    </div>
                    <div className="fin-check-formula">{chk.formula}</div>
                    <div className="fin-check-nums">
                      <span>Expected: {chk.expected ?? '—'}</span>
                      <span>Computed: {chk.computed ?? '—'}</span>
                      <span>Diff: {chk.diff !== null ? Number(chk.diff.toFixed(2)) : '—'}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Interactive Extracted Financial Table */}
          <div className="fin-table-card">
            <div className="fin-table-scroll">
              <table className="fin-table">
                <thead>
                  <tr>
                    <th className="fin-col-sticky fin-col-particulars">
                      Financial Particulars
                    </th>
                    {activeResult.columns.map((col, idx) => (
                      <th key={idx} className="fin-col-num">
                        <div className="fin-th-main">{col.label}</div>
                        {col.subtitle && col.subtitle !== col.label && (
                          <div className="fin-th-sub">{col.subtitle}</div>
                        )}
                      </th>
                    ))}
                    <th className="fin-col-page">Source Page</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRows.length === 0 ? (
                    <tr>
                      <td
                        colSpan={activeResult.columns.length + 2}
                        className="fin-no-matches"
                      >
                        No financial rows match your current filter.
                      </td>
                    </tr>
                  ) : (
                    filteredRows.map((row) => {
                      const isAbstract = row.row_type === 'abstract';
                      const isTotal = row.row_type === 'total';
                      const isEps = row.row_type === 'eps';
                      const rowClass = [
                        'fin-row',
                        isAbstract ? 'is-abstract' : '',
                        isTotal ? 'is-total' : '',
                        isEps ? 'is-eps' : '',
                        row.needs_review ? 'is-review' : '',
                        row.edited ? 'is-edited' : '',
                      ]
                        .filter(Boolean)
                        .join(' ');

                      const indentPx = Math.min(row.indent_level || 0, 6) * 20;
                      const isEditingThisLabel = editingLabelRowId === row.id;

                      return (
                        <tr key={row.id} className={rowClass}>
                          {/* Particulars (sticky column) */}
                          <td
                            className="fin-col-sticky fin-col-particulars"
                            onDoubleClick={() => {
                              setEditingLabelRowId(row.id);
                              setEditingLabelValue(row.label);
                            }}
                            title="Double-click to edit line item name"
                          >
                            <div
                              className="fin-particular-cell"
                              style={{ paddingLeft: `${indentPx}px` }}
                            >
                              {isEditingThisLabel ? (
                                <input
                                  autoFocus
                                  className="fin-inline-input is-label"
                                  value={editingLabelValue}
                                  onChange={(e) => setEditingLabelValue(e.target.value)}
                                  onBlur={commitLabelEdit}
                                  onKeyDown={(e) => {
                                    if (e.key === 'Enter') commitLabelEdit();
                                    if (e.key === 'Escape') setEditingLabelRowId(null);
                                  }}
                                />
                              ) : (
                                <>
                                  <span className="fin-label-text">{row.label}</span>
                                  {row.edited && (
                                    <span className="fin-edited-dot" title="Manually edited" />
                                  )}
                                  {row.needs_review && (
                                    <span
                                      className="fin-review-flag"
                                      title={row.review_note || 'Verify against source PDF'}
                                    >
                                      <AlertTriangle size={12} /> Review
                                    </span>
                                  )}
                                  <button
                                    type="button"
                                    className="fin-cell-action"
                                    title="Edit label"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setEditingLabelRowId(row.id);
                                      setEditingLabelValue(row.label);
                                    }}
                                  >
                                    <Edit3 size={11} />
                                  </button>
                                </>
                              )}
                            </div>
                          </td>

                          {/* Dynamic Financial Year Columns */}
                          {activeResult.columns.map((_, colIdx) => {
                            const cell: FinancialCell = row.cells[colIdx] || {
                              raw: '',
                              numeric: null,
                              type: 'blank',
                            };
                            const isEditing =
                              editingCell?.rowId === row.id && editingCell?.colIdx === colIdx;
                            const isNeg = isNegativeCell(cell);
                            const cellKey = `${row.id}-${colIdx}`;

                            return (
                              <td
                                key={colIdx}
                                className={`fin-col-num ${isNeg ? 'is-negative' : ''} ${
                                  cell.needs_review ? 'is-cell-review' : ''
                                } ${cell.type === 'text' ? 'is-text-cell' : ''}`}
                                onDoubleClick={() => {
                                  setEditingCell({ rowId: row.id, colIdx });
                                  setEditingValue(cell.raw || '');
                                }}
                                title="Double-click to edit value"
                              >
                                {isEditing ? (
                                  <input
                                    autoFocus
                                    className="fin-inline-input is-num"
                                    value={editingValue}
                                    onChange={(e) => setEditingValue(e.target.value)}
                                    onBlur={commitCellEdit}
                                    onKeyDown={(e) => {
                                      if (e.key === 'Enter') commitCellEdit();
                                      if (e.key === 'Escape') setEditingCell(null);
                                    }}
                                  />
                                ) : (
                                  <div className="fin-num-cell-inner">
                                    <span className="fin-cell-value">
                                      {cell.raw ? cell.raw : isAbstract ? '' : '—'}
                                    </span>
                                    {cell.raw && (
                                      <button
                                        type="button"
                                        className="fin-cell-action"
                                        title="Copy cell value"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          copyText(cell.raw, cellKey);
                                        }}
                                      >
                                        {copiedKey === cellKey ? (
                                          <Check size={11} color="#10b981" />
                                        ) : (
                                          <Copy size={11} />
                                        )}
                                      </button>
                                    )}
                                  </div>
                                )}
                              </td>
                            );
                          })}

                          {/* Source Page Reference (clickable preview modal) */}
                          <td className="fin-col-page">
                            {row.source_page && selectedFileId ? (
                              <button
                                type="button"
                                className="fin-page-badge"
                                onClick={() =>
                                  setPreviewTarget({
                                    fileId: selectedFileId,
                                    pageNum: row.source_page as number,
                                    label: row.label,
                                    snippet: row.raw_snippet,
                                    sourceTable: row.source_table,
                                  })
                                }
                                title={`Verify against page ${row.source_page} of source PDF`}
                              >
                                <Eye size={11} />
                                <span>p.{row.source_page}</span>
                              </button>
                            ) : (
                              <span className="fin-page-empty">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            <div className="fin-table-footer">
              <span>
                Tip: Double-click any financial value or line item to edit manually. Changes
                auto-save and are included in Excel &amp; PDF exports.
              </span>
              <span>
                Exports always include all {activeResult.rows.length} extracted rows regardless of
                search filter.
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Source Page Verification Modal */}
      {previewTarget && (
        <div
          className="fin-modal-backdrop"
          onClick={() => setPreviewTarget(null)}
          role="dialog"
          aria-modal="true"
        >
          <div className="fin-modal" onClick={(e) => e.stopPropagation()}>
            <div className="fin-modal-header">
              <div>
                <div className="fin-modal-eyebrow">
                  Source Page Verification • Page {previewTarget.pageNum}
                  {previewTarget.sourceTable ? ` • ${previewTarget.sourceTable}` : ''}
                </div>
                <h3>{previewTarget.label}</h3>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <a
                  href={`${API_BASE}/api/financial/preview/${previewTarget.fileId}/${previewTarget.pageNum}`}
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
                  onClick={() => setPreviewTarget(null)}
                  aria-label="Close preview"
                >
                  <X size={18} />
                </button>
              </div>
            </div>

            {previewTarget.snippet && (
              <div className="fin-modal-snippet">
                <label>Extracted Source Text Snippet</label>
                <code>{previewTarget.snippet}</code>
              </div>
            )}

            <div className="fin-modal-img-wrap">
              <img
                src={`${API_BASE}/api/financial/preview/${previewTarget.fileId}/${previewTarget.pageNum}`}
                alt={`Source PDF page ${previewTarget.pageNum}`}
              />
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
