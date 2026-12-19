import { describe, expect, it, vi } from 'vitest';
import { validateLookupResponse } from '../api/safecite';
import { AnswerPane } from '../features/lookup/AnswerPane';
import type { LookupResponse } from '../types/safecite';
import { fireEvent, render, screen } from '@testing-library/react';

describe('runtime citation validation', () => {
  it('rejects a citation that has no matching FDA record', () => {
    expect(() => validateLookupResponse({ state: 'answered', answer_markdown: 'Fact [1]', citations: [{ marker: '[1]', record_key: 'missing', source_id: 'R', source_type: 'recall', score: 0.8, excerpt: 'An FDA excerpt.' }], records: [], warnings: [], sources: { recalls: { status: 'not_requested' }, labels: { status: 'not_requested' } } })).toThrow(/unresolved citation/i);
  });

  it('renders the FDA excerpt as text and links it to the exact citation', () => {
    const response: LookupResponse = {
      state: 'answered', answer_markdown: 'Unverified sentence.', safety_notice: null,
      citations: [{ marker: '[1]', source_type: 'recall', source_id: 'R-1', record_key: 'key-1', score: 0.8, excerpt: 'The FDA notice includes reference [2].' }],
      sources: { recalls: { status: 'success', displayed_count: 1 }, labels: { status: 'no_matches', displayed_count: 0 } },
      records: [{ record_key: 'key-1', source_type: 'recall', source_id: 'R-1', endpoint: 'drug/enforcement', fetched_at: '2026-12-15T00:00:00Z', display: {}, raw: {} }], warnings: [],
    };
    const onSelect = vi.fn();
    render(<AnswerPane response={response} onSelect={onSelect} onChooseCandidate={() => undefined} />);
    expect(screen.getByText('The FDA notice includes reference [2].')).toBeVisible();
    expect(screen.queryByText('Unverified sentence.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'View cited FDA record [2]' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'View cited FDA record [1]' }));
    expect(onSelect).toHaveBeenCalledWith(response.citations[0]);
  });
});
