import React, { useEffect } from 'react';
import { BarChart3, Calculator, ShieldCheck, X, LayoutGrid, ArrowUpRight, Sparkles } from 'lucide-react';

export type ActiveFeature = 'financial' | 'figures' | 'traxcn';

interface FeatureNavMenuProps {
  isOpen: boolean;
  onToggle: () => void;
  onClose: () => void;
  activeFeature: ActiveFeature;
  onSelectFeature: (feature: ActiveFeature) => void;
  financialCount: number;
  figuresCount: number;
  traxcnCount: number;
}

export const FeatureNavMenu: React.FC<FeatureNavMenuProps> = ({
  isOpen,
  onToggle,
  onClose,
  activeFeature,
  onSelectFeature,
  financialCount,
  figuresCount,
  traxcnCount,
}) => {
  useEffect(() => {
    if (!isOpen) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, onClose]);

  const handleSelect = (feature: ActiveFeature) => {
    onSelectFeature(feature);
    onClose();
  };

  return (
    <>
      {/* Trigger button in header right area */}
      <button
        type="button"
        onClick={onToggle}
        className={`feature-menu-trigger ${isOpen ? 'is-open' : ''}`}
        aria-label="Open Doclear feature navigation menu"
        aria-expanded={isOpen}
        title="Switch between Financial Extractor, Figures Extractor, and Traxcn Text Removal"
      >
        <LayoutGrid size={15} className="feature-menu-trigger-icon" />
        <span className="feature-menu-trigger-label">Features</span>
      </button>

      {/* Backdrop */}
      {isOpen && (
        <div
          className="feature-drawer-backdrop"
          onClick={onClose}
          aria-hidden="true"
        />
      )}

      {/* Right-side Slide-Over Navigation Drawer */}
      <aside
        className={`feature-drawer ${isOpen ? 'is-open' : ''}`}
        aria-label="Feature Navigation Menu"
        aria-hidden={!isOpen}
      >
        <div className="feature-drawer-header">
          <div>
            <div className="feature-drawer-eyebrow">
              <Sparkles size={12} color="#38bdf8" />
              <span>Doclear Modules</span>
            </div>
            <h2 className="feature-drawer-title">Workspace Tools</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="feature-drawer-close"
            aria-label="Close navigation menu"
          >
            <X size={18} />
          </button>
        </div>

        <p className="feature-drawer-subtitle">
          Choose a module to launch. All three tools operate independently on your PDF documents.
        </p>

        <nav className="feature-drawer-list">
          {/* 1. Financial Extractor */}
          <button
            type="button"
            onClick={() => handleSelect('financial')}
            className={`feature-card ${activeFeature === 'financial' ? 'is-active is-financial' : ''}`}
          >
            <div className="feature-card-top">
              <div className="feature-card-icon financial">
                <BarChart3 size={22} />
              </div>
              <div className="feature-card-badges">
                {financialCount > 0 && (
                  <span className="feature-card-count">{financialCount} PDF{financialCount === 1 ? '' : 's'}</span>
                )}
                {activeFeature === 'financial' && (
                  <span className="feature-card-active-pill">Active</span>
                )}
              </div>
            </div>

            <div className="feature-card-body">
              <div className="feature-card-title-row">
                <h3>Financial Extractor</h3>
                <ArrowUpRight size={16} className="feature-card-arrow" />
              </div>
              <p>
                Extract the complete Statement of Profit and Loss table from MCA financial reports.
              </p>
            </div>

            <div className="feature-card-tags">
              <span>Full P&amp;L Table</span>
              <span>Excel &amp; PDF Export</span>
              <span>MCA XBRL / Generic</span>
            </div>
          </button>

          {/* 2. Figures Extractor */}
          <button
            type="button"
            onClick={() => handleSelect('figures')}
            className={`feature-card ${activeFeature === 'figures' ? 'is-active is-figures' : ''}`}
          >
            <div className="feature-card-top">
              <div className="feature-card-icon figures">
                <Calculator size={22} />
              </div>
              <div className="feature-card-badges">
                {figuresCount > 0 && (
                  <span className="feature-card-count">{figuresCount} PDF{figuresCount === 1 ? '' : 's'}</span>
                )}
                {activeFeature === 'figures' ? (
                  <span className="feature-card-active-pill">Active</span>
                ) : (
                  <span className="feature-card-new-pill">New</span>
                )}
              </div>
            </div>

            <div className="feature-card-body">
              <div className="feature-card-title-row">
                <h3>Figures Extractor</h3>
                <ArrowUpRight size={16} className="feature-card-arrow" />
              </div>
              <p>
                Extract only selected financial figures such as Revenue, EBITDA, PBT, PAT and other financial metrics from MCA reports.
              </p>
            </div>

            <div className="feature-card-tags">
              <span>Selective Metrics</span>
              <span>Custom Items</span>
              <span>Multi-Company</span>
            </div>
          </button>

          {/* 3. Traxcn Text Removal */}
          <button
            type="button"
            onClick={() => handleSelect('traxcn')}
            className={`feature-card ${activeFeature === 'traxcn' ? 'is-active is-traxcn' : ''}`}
          >
            <div className="feature-card-top">
              <div className="feature-card-icon traxcn">
                <ShieldCheck size={22} />
              </div>
              <div className="feature-card-badges">
                {traxcnCount > 0 && (
                  <span className="feature-card-count">{traxcnCount} PDF{traxcnCount === 1 ? '' : 's'}</span>
                )}
                {activeFeature === 'traxcn' && (
                  <span className="feature-card-active-pill">Active</span>
                )}
              </div>
            </div>

            <div className="feature-card-body">
              <div className="feature-card-title-row">
                <h3>Traxcn Text Removal</h3>
                <ArrowUpRight size={16} className="feature-card-arrow" />
              </div>
              <p>
                Remove unwanted PDF disclaimers while preserving your original financial reports.
              </p>
            </div>

            <div className="feature-card-tags">
              <span>100% Vector Preservation</span>
              <span>Batch Processing</span>
              <span>QA Audit</span>
            </div>
          </button>
        </nav>

        <div className="feature-drawer-footer">
          <div className="feature-drawer-footer-dot" />
          <span>Independent processing queues &amp; isolated storage per module</span>
        </div>
      </aside>
    </>
  );
};
