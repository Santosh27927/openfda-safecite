import type { Citation, LookupResponse } from '../../types/safecite';
import { CitationButton } from './CitationButton';

type Props = { response: LookupResponse; onSelect: (citation: Citation) => void; onChooseCandidate?: (candidate: string) => void };
export function AnswerPane({ response, onSelect, onChooseCandidate }: Props) {
  const title: Record<LookupResponse['state'], string> = { answered: 'Selected FDA passages', evidence_only: 'FDA records found', partial: response.citations.length ? 'Partial FDA evidence' : 'Partial FDA results', needs_clarification: 'One detail needed', unsupported_query: 'Try a medication query', no_matches: 'No matching records found', insufficient_confidence: 'Insufficient evidence for this question', failed: 'Lookup could not be completed' };
  return (
    <section className={`answer-card state-${response.state}`}>
      <div className="answer-heading" aria-live="polite">
        <span className="answer-mark">{response.state === 'answered' || response.state === 'evidence_only' ? '✓' : 'i'}</span>
        <div><div className="eyebrow">{response.state === 'answered' ? 'SELECTED FDA PASSAGES' : 'LOOKUP STATUS'}</div><h2>{response.code === 'PERSONAL_MEDICAL_ADVICE' ? 'Medical advice is not available' : title[response.state]}</h2></div>
        {response.top_score != null && <span className="score-tag">Relevance {response.top_score.toFixed(2)}</span>}
      </div>
      {response.resolved_medication && <p className="resolved-medication">FDA lookup for <strong>{response.resolved_medication}</strong></p>}
      {response.citations.length > 0 && (
        <div className="answer-copy">
          {response.citations.map((citation) => (
            <blockquote key={citation.marker}>
              <p>{citation.excerpt} <CitationButton marker={citation.marker} onClick={() => onSelect(citation)} /></p>
            </blockquote>
          ))}
        </div>
      )}
    {response.safety_notice && <p className="safety-notice"><span>ⓘ</span>{response.safety_notice}</p>}
    {(response.message || response.clarification_message) && <p className="state-message">{response.clarification_message ?? response.message}</p>}
    {response.unanswered_topics && response.unanswered_topics.length > 0 && <p className="topic-gap">Not covered in this result: {response.unanswered_topics.join(', ')}.</p>}
    {onChooseCandidate && response.selection_token && response.candidates && response.candidates.length > 0 && <div className="candidate-list" aria-label="Medication candidates">{response.candidates.map((candidate) => <button key={candidate} onClick={() => onChooseCandidate(candidate)}>{candidate}</button>)}<p>Select one medicine to confirm it for this question.</p></div>}
    {response.state === 'insufficient_confidence' && response.threshold != null && <p className="threshold-note">Required relevance: {response.threshold.toFixed(2)}. No clinical answer was generated.</p>}
    {response.warnings.length > 0 && <ul className="warnings">{response.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}
    {response.citations.length > 0 && <div className="citation-legend"><div className="eyebrow">CITED FDA RECORDS</div>{response.citations.map((citation) => <button key={citation.marker} onClick={() => onSelect(citation)}><span>{citation.marker}</span>{citation.source_type === 'recall' ? 'Recall' : 'SPL label'} · {citation.source_id} ↗</button>)}</div>}
      {response.sources && <div className="sources-strip">{(['recalls', 'labels'] as const).map((key) => {
        const source = response.sources[key];
        return <span key={key} className={`source-state ${source.status}`}><i />{key === 'recalls' ? 'Recalls' : 'Labels'} · {source.status === 'success' ? `${source.displayed_count ?? 0} found` : source.status.replace('_', ' ')}{source.cached ? ' · cached' : ''}</span>;
      })}</div>}
    </section>
  );
}
