import { useEffect, useState } from 'react';
import type { Citation, EvidenceRecord } from '../../types/safecite';
import { RecordCard } from './RecordCard';
type Props = { records: EvidenceRecord[]; citations: Citation[]; selectedKey: string | null; selectedMarker: string | null; loading?: boolean; pendingSearch?: string | null; state?: string; message?: string | null; cancelled?: boolean; preferLabels?: boolean };
export function EvidencePane({ records, citations, selectedKey, selectedMarker, loading = false, pendingSearch, state, message, cancelled = false, preferLabels = false }: Props) {
  const [showAll, setShowAll] = useState(false);
  useEffect(() => { setShowAll(false); }, [records]);
  const citedKeys = new Set(citations.map((citation) => citation.record_key));
  const hasCited = citedKeys.size > 0;
  const labelRecords = records.filter((record) => record.source_type === 'label');
  const recallRecords = records.filter((record) => record.source_type === 'recall');
  const preferLabelRecords = preferLabels && labelRecords.length > 0;
  const orderedRecords = preferLabelRecords ? [...labelRecords, ...recallRecords] : records;
  const visibleRecords = showAll
    ? orderedRecords
    : (preferLabelRecords ? labelRecords : (hasCited ? records.filter((record) => citedKeys.has(record.record_key)) : records));
  const canShowRecalls = preferLabelRecords && recallRecords.length > 0;
  const showRecordToggle = canShowRecalls || (!preferLabelRecords && hasCited);
  if (loading) return <aside id="evidence-pane" className="evidence-pane empty-evidence" aria-label="FDA evidence records">
    <div className="pane-heading"><div><div className="eyebrow">SOURCE RECORDS</div><h2>FDA evidence</h2></div><span className="live-dot">OpenFDA</span></div>
    <div className="loading-card evidence-loading" role="status"><span className="spinner" /><span>Loading FDA evidence for <strong>{pendingSearch || 'your search'}</strong>. Recall and label records will appear here.</span></div>
  </aside>;
  if (cancelled) return <aside id="evidence-pane" className="evidence-pane empty-evidence" aria-label="FDA evidence records"><div className="pane-heading"><div><div className="eyebrow">SOURCE RECORDS</div><h2>FDA evidence</h2></div><a className="back-to-answer" href="#answer-pane">↑ Answer</a></div><div className="evidence-empty cancelled"><h3>Lookup cancelled</h3><p>Start a new search when you’re ready to load FDA records.</p></div></aside>;
  if (!records.length) {
    const empty = state === 'no_matches'
      ? ['No matching FDA records', message || 'OpenFDA returned no matching records for this search. A no-match result does not establish safety.']
      : state === 'failed' || state === 'partial'
        ? ['FDA records unavailable', message || 'An FDA source could not be reached. Retry the lookup to try again.']
        : state === 'unsupported_query'
          ? ['No FDA search was run', message || 'This request is outside the supported lookup scope.']
          : state === 'insufficient_confidence'
            ? ['No supporting passage selected', message || 'The available evidence did not support an answer.']
            : state === 'needs_clarification'
              ? ['Confirm the medication', message || 'Choose one medicine before searching FDA records.']
              : ['Evidence will appear here', 'Run a lookup to inspect matching FDA records and their source details.'];
    return <aside id="evidence-pane" className="evidence-pane empty-evidence" aria-label="FDA evidence records"><div className="pane-heading"><div><div className="eyebrow">SOURCE RECORDS</div><h2>FDA evidence</h2></div><a className="back-to-answer" href="#answer-pane">↑ Answer</a></div><div className={`evidence-empty ${state || 'idle'}`}><h3>{empty[0]}</h3><p>{empty[1]}</p></div></aside>;
  }
  return <aside id="evidence-pane" className="evidence-pane" aria-label="FDA evidence records"><div className="pane-heading"><div><div className="eyebrow">SOURCE RECORDS</div><h2>FDA evidence <span className="count-pill">{records.length}</span></h2></div><div className="pane-heading-actions"><a className="back-to-answer" href="#answer-pane">↑ Answer</a><span className="live-dot">OpenFDA</span></div></div>
    <div className="evidence-count-note">{citations.length} cited · {records.length} retrieved</div>
    {['partial', 'failed', 'evidence_only', 'insufficient_confidence'].includes(state || '') && message && <div className={`evidence-status ${state}`} role="status">{message}</div>}
    <div className="record-list">{visibleRecords.map((record) => {
      const cited = citations.find((citation) => citation.marker === selectedMarker && citation.record_key === record.record_key);
      const citationMarkers = citations.filter((citation) => citation.record_key === record.record_key).map((citation) => citation.marker);
      return <RecordCard key={record.record_key} record={record} highlighted={record.record_key === selectedKey} selectedMarker={cited?.marker} selectedSection={cited?.section ?? null} selectedExcerpt={cited?.excerpt} citationMarkers={citationMarkers} />;
    })}</div>
    {canShowRecalls && !showAll && (
      <div className="evidence-prompt" role="status">Label records are shown first. Do you also want recall records?</div>
    )}
    {showRecordToggle && (
      <button type="button" className="show-all-records" onClick={() => setShowAll((value) => !value)}>
        {canShowRecalls
          ? (showAll ? 'Show label records only' : `Show recall records too (${recallRecords.length})`)
          : (showAll ? 'Show cited records only' : `Show all retrieved records (${records.length})`)}
      </button>
    )}
  </aside>;
}
