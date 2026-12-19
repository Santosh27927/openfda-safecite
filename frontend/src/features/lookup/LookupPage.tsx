import { useState } from 'react';
import type { Citation } from '../../types/safecite';
import { AnswerPane } from './AnswerPane';
import { EvidencePane } from './EvidencePane';
import { PhotoLookup } from './PhotoLookup';
import { SearchForm } from './SearchForm';
import { useLookup } from './useLookup';
import { isBareMedicationName } from './medicationName';

export function LookupPage() {
  const { response, loading, pendingSearch, error, cancelled, submit, reset, cancel } = useLookup();
  const [query, setQuery] = useState('');
  const [evidenceOnly, setEvidenceOnly] = useState(false);
  const [submittedQuestion, setSubmittedQuestion] = useState('');
  const [selectedMarker, setSelectedMarker] = useState<string | null>(null);
  const [directSearch, setDirectSearch] = useState(false);
  const selectedKey = response?.citations.find((citation) => citation.marker === selectedMarker)?.record_key ?? null;
  function select(citation: Citation) {
    if (!citation.marker) return;
    const record = response?.records.find((item) => item.record_key === citation.record_key);
    if (!record) return;
    setSelectedMarker(citation.marker);
    const card = document.getElementById(`record-${record.record_key}`);
    const section = citation.section ? document.getElementById(`record-${record.record_key}-${citation.section}`) : null;
    const target = section ?? card;
    if (target) {
      const pane = target.closest('.evidence-pane') as HTMLElement | null;
      const paneScrollsIndependently = pane && pane.clientHeight > 0 && pane.scrollHeight > pane.clientHeight + 1
        && getComputedStyle(pane).overflowY !== 'visible';
      if (pane && paneScrollsIndependently) {
        const top = target.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop - 16;
        pane.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      } else {
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      target.focus({ preventScroll: true });
    }
  }
  function changeMode(direct: boolean) {
    if (evidenceOnly === direct) return;
    reset();
    setEvidenceOnly(direct);
    setQuery('');
    setSelectedMarker(null);
    setDirectSearch(direct);
  }
  function search(text: string) {
    const direct = evidenceOnly || isBareMedicationName(text);
    setSelectedMarker(null);
    setDirectSearch(direct);
    setSubmittedQuestion(evidenceOnly || direct ? '' : text);
    void submit(direct ? { medicationName: text } : { query: text });
  }
  function searchFromPhoto(medicationName: string) {
    setEvidenceOnly(true);
    setDirectSearch(true);
    setQuery(medicationName);
    setSubmittedQuestion('');
    setSelectedMarker(null);
    void submit({ medicationName });
  }

  function chooseCandidate(candidate: string) {
    setSelectedMarker(null);
    if (!response?.selection_token) return;
    void submit({ query: submittedQuestion, selectedMedication: candidate, selectionToken: response.selection_token });
  }
  const candidatesAreCurrent = !evidenceOnly && submittedQuestion === query.trim();
  return <main className="app-shell">
    <header className="topbar"><a className="brand" href="#top" aria-label="SafeCite home"><span className="brand-icon">S</span><span>SafeCite<small>OpenFDA recall and labeling lookup</small></span></a><div className="topbar-right"><span className="live-dot">OPENFDA DATA</span><a href="https://open.fda.gov/apis/drug/" target="_blank" rel="noreferrer">About OpenFDA ↗</a></div></header>
    <nav className="mobile-jump" aria-label="Page sections"><a href="#answer-pane">Answer</a><a href="#evidence-pane">FDA evidence</a></nav>
    <div className="workspace" id="top"><section className="query-pane" id="answer-pane"><div className="welcome"><div className="welcome-icon">✳</div><div><div className="eyebrow">CITATION FIRST · OPENFDA</div><h2>Find FDA recall and labeling records with sources you can inspect.</h2><p>Search one medication and trace each excerpt to an OpenFDA record.</p></div></div>
      <SearchForm query={query} onQueryChange={setQuery} onSubmit={search} loading={loading} evidenceOnly={evidenceOnly} onModeChange={changeMode} />
      <PhotoLookup onConfirm={searchFromPhoto} disabled={loading} />
      {loading && <div className="loading-card" role="status"><span className="spinner" />{directSearch ? 'Searching FDA records…' : 'Searching FDA records and checking source relevance…'}<button type="button" className="cancel-button" onClick={cancel}>Cancel lookup</button></div>}
      {error && <div className="error-card" role="alert"><strong>We couldn’t finish that lookup.</strong><p>{error}</p></div>}
      {cancelled && <div className="cancelled-card" role="status">Lookup cancelled. You can retry this search.</div>}
      {response && <AnswerPane response={response} onSelect={select} onChooseCandidate={candidatesAreCurrent && response.selection_token ? chooseCandidate : undefined} />}
      <footer className="disclaimer"><span>Data provided by the U.S. Food and Drug Administration (https://open.fda.gov). SafeCite is independent and not endorsed by the FDA. Not medical advice—consult a healthcare professional.</span><div className="legal-links"><a href="/privacy.html">Privacy</a><a href="/terms.html">Terms</a><a href="/accessibility.html">Accessibility</a><a href="/contact.html">Contact</a></div></footer>
    </section><EvidencePane records={response?.records ?? []} citations={response?.citations ?? []} selectedKey={selectedKey} preferLabels={directSearch} selectedMarker={selectedMarker} loading={loading} pendingSearch={pendingSearch} state={response?.state} message={response?.message} cancelled={cancelled} /></div>
  </main>;
}
