import { FormEvent } from 'react';

const questionSuggestions = ['Show a recall reason and boxed warning for metformin', 'Was valsartan recalled?', 'Check amoxicillin labeling'];
const medicationSuggestions = ['Acetaminophen', 'Aspirin', 'Metformin', 'Valsartan'];
type Props = {
  query: string;
  onQueryChange: (query: string) => void;
  onSubmit: (query: string) => void;
  loading: boolean;
  evidenceOnly?: boolean;
  onModeChange?: (direct: boolean) => void;
};
export function SearchForm({ query, onQueryChange, onSubmit, loading, evidenceOnly = false, onModeChange }: Props) {
  const maxLength = evidenceOnly ? 100 : 500;
  const suggestions = evidenceOnly ? medicationSuggestions : questionSuggestions;
  function submit(event: FormEvent) { event.preventDefault(); if (query.trim() && !loading) onSubmit(query.trim()); }
  return <section className="search-card">
    <div className="eyebrow">OPENFDA RECALL AND LABELING LOOKUP</div><h1>What medication should we look up?</h1>
    {onModeChange && <div className="suggestions lookup-mode" role="group" aria-label="Lookup mode">
      <button type="button" aria-pressed={!evidenceOnly} onClick={() => onModeChange(false)} disabled={loading}>Ask a question</button>
      <button type="button" aria-pressed={evidenceOnly} onClick={() => onModeChange(true)} disabled={loading}>Search by medication name</button>
    </div>}
    <form onSubmit={submit}>
      <label className="sr-only" htmlFor="query">{evidenceOnly ? 'Medication name' : 'Medication question'}</label>
      <textarea id="query" value={query} maxLength={maxLength} onChange={(e) => onQueryChange(e.target.value)}
        placeholder={evidenceOnly ? 'Enter a medication name, such as aspirin' : 'Ask about a medication recall or label…'} rows={evidenceOnly ? 2 : 3} />
      <div className="form-bottom"><span>{query.length}/{maxLength}</span><button className="primary-button" disabled={!query.trim() || loading}>{loading ? 'Searching…' : 'Search FDA records'} <span aria-hidden="true">→</span></button></div>
    </form>
    <p className="privacy-note">{evidenceOnly
      ? 'Privacy notice: This lookup sends the medication name to OpenFDA only. Do not enter your name or personal health identifiers.'
      : 'Privacy notice: Medication questions are sent to Fireworks AI for processing and medication terms are sent to OpenFDA. Do not enter your name or personal health identifiers.'}</p>
    <p className="privacy-note emergency-note">If this is a medical emergency, contact local emergency services immediately. In the U.S., Poison Help is 1-800-222-1222.</p>
    <div className="suggestions"><span>Try a search</span>{suggestions.map((item) => <button key={item} type="button" onClick={() => { onQueryChange(item); onSubmit(item); }} disabled={loading}>{item}</button>)}</div>
  </section>;
}
