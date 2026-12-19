import { useEffect, useState } from 'react';
import { fetchRawRecord } from '../../api/safecite';
import type { EvidenceRecord } from '../../types/safecite';

const FIELD_PREVIEW_LENGTH = 420;
type Props = {
  record: EvidenceRecord;
  highlighted: boolean;
  selectedMarker?: string;
  selectedSection?: string | null;
  selectedExcerpt?: string;
  citationMarkers?: string[];
};

function valueText(value: unknown): string {
  return Array.isArray(value) ? value.map(valueText).join(', ')
    : typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? '');
}

function displayValue(key: string, value: unknown): string {
  if (key !== 'match_basis' || !Array.isArray(value)) return valueText(value);
  const basis = new Set(value.filter((item): item is string => typeof item === 'string'));
  if (basis.has('product_identifier') && basis.has('product_description')) return 'Product identifiers and recall description';
  if (basis.has('product_identifier')) return 'Product identifiers';
  if (basis.has('product_description')) return 'Recall description only';
  return 'OpenFDA matched; exact field could not be confirmed';
}

function FieldContent({ text, cited, marker, excerpt }: { text: string; cited: boolean; marker?: string; excerpt?: string }) {
  const [fullOpen, setFullOpen] = useState(false);
  const citedExcerpt = cited && excerpt?.trim() ? excerpt.trim() : null;
  if (citedExcerpt) {
    const showFull = text.length > citedExcerpt.length + 120;
    return <>
      <blockquote className="cited-excerpt">
        {citedExcerpt}{marker && <span className="excerpt-marker">{marker}</span>}
      </blockquote>
      {showFull && <details className="field-details" onToggle={(event) => setFullOpen(event.currentTarget.open)}>
        <summary>Show full field</summary>
        {fullOpen && <div className="field-full">{text}</div>}
      </details>}
    </>;
  }
  if (text.length <= FIELD_PREVIEW_LENGTH) return <>{text}</>;
  return <>
    <p className="field-preview">{text.slice(0, FIELD_PREVIEW_LENGTH).trimEnd()}…</p>
    <details className="field-details" onToggle={(event) => setFullOpen(event.currentTarget.open)}>
      <summary>Show full field</summary>
      {fullOpen && <div className="field-full">{text}</div>}
    </details>
  </>;
}

export function RecordCard({ record, highlighted, selectedMarker, selectedSection, selectedExcerpt, citationMarkers = [] }: Props) {
  const [rawOpen, setRawOpen] = useState(false);
  const [rawData, setRawData] = useState<Record<string, unknown> | null>(null);
  const [rawLoading, setRawLoading] = useState(false);
  const [rawError, setRawError] = useState<string | null>(null);
  const hasInlineRaw = Object.keys(record.raw).length > 0;
  useEffect(() => {
    if (!rawOpen || hasInlineRaw) return;
    let active = true;
    setRawLoading(true); setRawError(null);
    fetchRawRecord(record.source_type, record.source_id).then((raw) => { if (active) setRawData(raw); })
      .catch((err: unknown) => { if (active) setRawError(err instanceof Error ? err.message : 'Could not load the raw FDA record.'); })
      .finally(() => { if (active) setRawLoading(false); });
    return () => { active = false; };
  }, [rawOpen, hasInlineRaw, record.source_type, record.source_id]);
  const title = record.source_type === 'recall' ? 'Enforcement recall' : 'Drug product label';
  const fields = Object.entries(record.display).filter(([, value]) => valueText(value).trim());
  const fdaField = record.source_type === 'recall' ? 'recall_number' : 'id';
  const fdaEndpoint = record.source_type === 'recall' ? 'enforcement' : 'label';
  const sourceUrl = `https://api.fda.gov/drug/${fdaEndpoint}.json?search=${encodeURIComponent(`${fdaField}:"${record.source_id}"`)}&limit=1`;
  return <article id={`record-${record.record_key}`} tabIndex={-1} className={`record-card${highlighted ? ' is-highlighted' : ''}`} aria-label={`${title} ${record.source_id}`}>
    <div className="record-top"><span className={`source-pill ${record.source_type}`}>{title}</span><span className={`selected-tag${citationMarkers.length ? '' : ' not-cited'}`}>{citationMarkers.length ? `Cited in answer · ${citationMarkers.join(', ')}` : 'Retrieved · not cited'}</span>{selectedMarker && <span className="selected-tag">Selected {selectedMarker}</span>}</div>
    <h3>{record.source_id}</h3>
    <dl className="record-fields">{fields.map(([key, value]) => {
      const cited = selectedSection === key;
      return <div key={key} id={`record-${record.record_key}-${key}`} tabIndex={-1} data-section={key} className={cited ? 'cited-field' : undefined}>
        <dt>{key.replace(/_/g, ' ')}{cited && selectedMarker && <span className="field-selected-tag">Cited {selectedMarker}</span>}</dt>
        <dd><FieldContent key={cited ? 'cited' : 'plain'} text={displayValue(key, value)} cited={cited} marker={selectedMarker} excerpt={selectedExcerpt} /></dd>
      </div>;
    })}</dl>
    <div className="record-meta"><span>{record.endpoint}</span><span>Fetched {new Date(record.fetched_at).toLocaleString()}</span>{record.source_last_updated && <span>FDA data updated {record.source_last_updated}</span>}<a className="source-link" href={sourceUrl} target="_blank" rel="noreferrer">OpenFDA record ↗</a></div>
    <details onToggle={(event) => setRawOpen(event.currentTarget.open)}><summary>View raw FDA record</summary>
      {rawOpen && (rawLoading ? <p className="raw-status" role="status">Loading raw FDA record…</p>
        : rawError ? <p className="raw-status error" role="alert">{rawError}</p>
          : <pre>{JSON.stringify(rawData ?? record.raw, null, 2)}</pre>)}
    </details>
  </article>;
}
