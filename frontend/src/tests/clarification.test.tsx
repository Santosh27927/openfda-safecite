import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { LookupPage } from '../features/lookup/LookupPage';

const noMatches = {
  state: 'no_matches', code: 'NO_FDA_MATCHES', message: 'No records.',
  citations: [], records: [], warnings: [],
  sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } },
};

describe('clarification follow-up', () => {
  afterEach(() => vi.restoreAllMocks());

  it('preserves the original question and sends the selected medication separately', async () => {
    const calls: Array<Record<string, unknown>> = [];
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_input, init) => {
      const payload = JSON.parse(String(init?.body));
      calls.push(payload);
      const body = calls.length === 1
        ? { ...noMatches, state: 'needs_clarification', candidates: ['Example Product A', 'Example Product B'], selection_token: 'signed-test-selection-token-123456789', message: 'Which medication?' }
        : noMatches;
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    render(<LookupPage />);
    const question = 'What are the contraindications for this medicine?';
    fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: question } });
    fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
    fireEvent.click(await screen.findByRole('button', { name: 'Example Product A' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(calls[0]).toEqual({ query: question, include_raw: false });
    expect(calls[1]).toEqual({ query: question, selected_medication: 'Example Product A', selection_token: 'signed-test-selection-token-123456789', include_raw: false });
    expect(screen.getByLabelText(/medication question/i)).toHaveValue(question);
  });
});
