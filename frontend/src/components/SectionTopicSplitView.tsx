import { useState, type ReactNode } from 'react';
import type { MatchRow } from '../types/models';
import type { ProtectionTabKey, SectionTopicTab } from '../lib/protectionDisplay';
import { MaintenanceClauseCard } from './MaintenanceClauseEvidence';
import { ManagementCard } from './ManagementInformation';
import { ProtectionInformationCards } from './ProtectionEvidence';
import { SourceDocumentViewer } from './SourceDocumentViewer';
import { HorizontalTabRail } from './HorizontalTabRail';

export function SectionTopicSplitView({
  category,
  tabs,
  renderComparison,
  openEvidence,
  loadSourceDocument,
}: {
  category: 'proteksi' | 'manajemen' | 'perawatan';
  tabs: SectionTopicTab[];
  renderComparison: () => ReactNode;
  openEvidence: (documentId: string, page?: number) => void;
  loadSourceDocument: (documentId: string) => Promise<Blob>;
}) {
  const [activeKey, setActiveKey] = useState('');
  const [source, setSource] = useState<{
    documentId: string;
    page?: number;
    title: string;
  } | null>(null);

  if (!tabs.length) {
    return <p className="matching-filter-empty">Tidak ada field yang sesuai pencarian atau filter.</p>;
  }

  const activeTab = tabs.find((tab) => tab.key === activeKey) ?? tabs[0];
  const label =
    category === 'proteksi'
      ? 'Program Proteksi'
      : category === 'manajemen'
        ? 'Sistem Manajemen'
        : 'Dokumen Program Perawatan';
  const comparisonTabs = tabs.filter((tab) => (tab.group ?? (tab.key === 'perbandingan' ? 'comparison' : 'content')) === 'comparison');
  const contentTabs = tabs.filter((tab) => (tab.group ?? (tab.key === 'perbandingan' ? 'comparison' : 'content')) === 'content');

  const renderTabButton = (tab: SectionTopicTab) => {
    const isActive = tab.key === activeTab.key;
    const showBadge = tab.status === 'REVIEW' || tab.status === 'MISMATCH';
    const badgeText = tab.badgeLabel ?? (tab.status === 'MISMATCH' ? 'Mismatch' : 'Review');
    return (
      <button
        key={tab.key}
        type="button"
        role="tab"
        aria-selected={isActive}
        className={`personnel-doc-tab ${isActive ? 'active' : ''}`}
        onClick={() => setActiveKey(tab.key)}
      >
        <div className="doc-tab-top">
          <span
            className={`doc-tab-status-dot status-dot-${tab.status.toLowerCase()}`}
            aria-hidden="true"
          />
          <span className="doc-tab-title">{tab.label}</span>
          {showBadge && (
            <span className="doc-tab-badges">
              <span className={`doc-tab-badge-status status-${tab.status.toLowerCase()}`}>
                {badgeText}
              </span>
            </span>
          )}
        </div>
        <div className="doc-tab-owner">{tab.subtitle}</div>
      </button>
    );
  };

  return (
    <div className="personnel-documents">
      <aside className="personnel-doc-sidebar">
        <HorizontalTabRail ariaLabel={`Bagian ${label}`}>
          {comparisonTabs.length > 0 && (
            <div className="personnel-tab-group">
              <div className="personnel-doc-list-title">Perbandingan Formulir</div>
              <div className="personnel-tab-group-row">{comparisonTabs.map(renderTabButton)}</div>
            </div>
          )}
          {comparisonTabs.length > 0 && contentTabs.length > 0 && (
            <div className="topic-tab-divider" aria-hidden="true" />
          )}
          {contentTabs.length > 0 && (
            <div className="personnel-tab-group">
              <div className="personnel-doc-list-title">Kelengkapan Isi Dokumen</div>
              <div className="personnel-tab-group-row">{contentTabs.map(renderTabButton)}</div>
            </div>
          )}
        </HorizontalTabRail>
      </aside>

      <section className="personnel-doc-content" key={activeTab.key} role="tabpanel">
        <div className="personnel-doc-header">
          <div className="personnel-doc-title-group">
            <h3>{activeTab.headerTitle}</h3>
          </div>
        </div>

        {activeTab.key === 'perbandingan' ? (
          renderComparison()
        ) : category === 'proteksi' ? (
          <div className="protection-tab-panel">
            <ProtectionInformationCards
              tabKey={activeTab.key as ProtectionTabKey}
              rows={activeTab.rows}
              openEvidence={(documentId, page, title) => setSource({ documentId, page, title })}
            />
          </div>
        ) : category === 'perawatan' && activeTab.key === 'uji-kesesuaian' ? (
          <div className="protection-tab-panel">
            {activeTab.rows.map((row: MatchRow) => (
              <MaintenanceClauseCard
                key={row.id}
                row={row}
                open={(page) =>
                  row.document_id &&
                  setSource({
                    documentId: row.document_id,
                    page,
                    title: row.field,
                  })
                }
              />
            ))}
          </div>
        ) : (
          <div className="protection-tab-panel">
            {activeTab.rows.map((row: MatchRow) => (
              <ManagementCard
                key={row.id}
                row={row}
                open={(page) =>
                  row.document_id &&
                  setSource({
                    documentId: row.document_id,
                    page,
                    title: row.field,
                  })
                }
              />
            ))}
          </div>
        )}
      </section>

      {source?.documentId && (
        <SourceDocumentViewer
          documentId={source.documentId}
          page={source.page}
          title={source.title}
          loadDocument={loadSourceDocument}
          openExternal={openEvidence}
          close={() => setSource(null)}
        />
      )}
    </div>
  );
}
