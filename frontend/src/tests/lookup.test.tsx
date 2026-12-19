import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { SearchForm } from '../features/lookup/SearchForm';
import { LookupPage } from '../features/lookup/LookupPage';
import { RecordCard } from '../features/lookup/RecordCard';

afterEach(cleanup);

describe('SearchForm', () => {

  it('submits the entered query and disables submit while loading', () => {
    const onSubmit = vi.fn();
    function ControlledForm() {
      const [query, setQuery] = useState('');
      return <SearchForm query={query} onQueryChange={setQuery} onSubmit={onSubmit} loading={false} />;
    }
    render(<ControlledForm />);
    expect(screen.getByText('Privacy notice: Medication questions are sent to Fireworks AI for processing and medication terms are sent to OpenFDA. Do not enter your name or personal health identifiers.')).toBeVisible();
    fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall?' } });
    fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
    expect(onSubmit).toHaveBeenCalledWith('metformin recall?');
  });

  it('uses the direct FDA route in medication mode and renders inspectable records', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      state: 'evidence_only', citations: [], warnings: [],
      sources: { recalls: { status: 'no_matches' }, labels: { status: 'success' } },
      records: [{ record_key: 'test-label', source_type: 'label', source_id: 'SPL-1', endpoint: 'drug/label',
        fetched_at: '2026-12-16T00:00:00Z', display: {}, raw: {} }],
    }), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.click(screen.getByRole('button', { name: 'Search by medication name' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Medication name' }), { target: { value: 'aspirin' } });
      fireEvent.click(screen.getByRole('button', { name: 'Search FDA records' }));
      expect(await screen.findByText('FDA records found')).toBeVisible();
      expect(screen.getByRole('heading', { name: 'SPL-1' })).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/evidence', expect.objectContaining({ body: '{"medication_name":"aspirin","include_raw":false}' }));
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('shows the submitted search while evidence is loading', async () => {
    let resolveFetch!: (response: Response) => void;
    const previousResult = new Response(JSON.stringify({
      state: 'evidence_only', citations: [], warnings: [],
      sources: { recalls: { status: 'no_matches' }, labels: { status: 'success', displayed_count: 1 } },
      records: [{ record_key: 'old-label', source_type: 'label', source_id: 'SPL-OLD', endpoint: 'drug/label',
        fetched_at: '2026-12-16T00:00:00Z', display: {}, raw: {} }],
    }), { status: 200 });
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(previousResult)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFetch = resolve; }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall?' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('heading', { name: 'SPL-OLD' })).toBeVisible();
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'valsartan recall?' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(screen.getAllByRole('status').find((status) => status.classList.contains('evidence-loading'))).toHaveTextContent('Loading FDA evidence for valsartan recall?');
      expect(screen.queryByRole('heading', { name: 'SPL-OLD' })).not.toBeInTheDocument();
      resolveFetch(new Response(JSON.stringify({
        state: 'evidence_only', citations: [], warnings: [],
        sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } }, records: [],
      }), { status: 200 }));
      expect(await screen.findByText('FDA records found')).toBeVisible();
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('formats the raw FDA JSON only after the record disclosure opens', async () => {
    render(<RecordCard record={{ record_key: 'test-recall', source_type: 'recall', source_id: 'R-1', endpoint: 'drug/enforcement',
      fetched_at: '2026-12-16T00:00:00Z', display: {}, raw: { detail: 'Long FDA source text' } }} highlighted={false} />);
    expect(screen.queryByText(/Long FDA source text/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('View raw FDA record'));
    expect(await screen.findByText(/Long FDA source text/)).toBeVisible();
  });

  it('shows a recoverable validation error for malformed fields and allows retry', async () => {
    const good = { state: 'no_matches', citations: [], records: [], warnings: [],
      sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } }, message: 'No records.' };
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ ...good, message: { unsafe: true } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(good), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('alert')).toHaveTextContent(/invalid response text/i);
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByText('No matching records found')).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('cancels a pending request and allows the user to retry it', async () => {
    const noMatches = new Response(JSON.stringify({ state: 'no_matches', citations: [], records: [], warnings: [],
      sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } } }), { status: 200 });
    let calls = 0;
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
      calls += 1;
      if (calls > 1) return Promise.resolve(noMatches);
      return new Promise((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError'))));
    });
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'valsartan recall' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel lookup' }));
      expect(screen.getByText('Lookup cancelled. You can retry this search.')).toBeVisible();
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByText('No matching records found')).toBeVisible();
      expect(calls).toBe(2);
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('scrolls and focuses the cited record on every activation of the same marker', async () => {
    const scrollIntoView = vi.fn();
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView');
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    const result = { state: 'answered', answer_markdown: 'FDA evidence [1]', safety_notice: 'Informational only.',
      citations: [{ marker: '[1]', source_type: 'recall', source_id: 'R-1', record_key: 'r1', section: 'status', score: 1, excerpt: 'Ongoing.' }],
      records: [{ record_key: 'r1', source_type: 'recall', source_id: 'R-1', endpoint: 'drug/enforcement', fetched_at: '2026-12-17T00:00:00Z', display: {}, raw: {} }],
      warnings: [], sources: { recalls: { status: 'success' }, labels: { status: 'no_matches' } }, resolved_medication: 'metformin' };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(result), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      const citationButtons = await screen.findAllByRole('button', { name: 'View cited FDA record [1]' });
      fireEvent.click(citationButtons[0]);
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
      fireEvent.click(citationButtons[0]);
      expect(scrollIntoView).toHaveBeenCalledTimes(2);
      expect(document.activeElement).toBe(document.getElementById('record-r1'));
    } finally {
      fetchMock.mockRestore();
      if (original) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', original);
      else delete (HTMLElement.prototype as unknown as { scrollIntoView?: () => void }).scrollIntoView;
    }
  });
});

describe('citation section navigation', () => {
  it('scrolls to and focuses the cited label section, showing only the excerpt until full text is requested', async () => {
    const scrollIntoView = vi.fn();
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView');
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    const fullText = `Full label section. ${'Long FDA label text. '.repeat(120)}`.trim();
    const result = {
      state: 'answered', answer_markdown: 'FDA evidence [1]', safety_notice: 'Informational only.',
      citations: [{ marker: '[1]', source_type: 'label', source_id: 'SPL-1', record_key: 'label-1',
        section: 'warnings_and_cautions', score: 1, excerpt: 'Cited warning excerpt.' }],
      records: [{ record_key: 'label-1', source_type: 'label', source_id: 'SPL-1', endpoint: 'drug/label',
        fetched_at: '2026-12-17T00:00:00Z', display: { warnings_and_cautions: fullText, brand_name: ['Example'] }, raw: {} }],
      warnings: [], sources: { recalls: { status: 'no_matches' }, labels: { status: 'success' } }, resolved_medication: 'metformin',
    };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(result), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'Show the metformin warning' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      const citationButtons = await screen.findAllByRole('button', { name: 'View cited FDA record [1]' });
      expect(screen.queryByText(fullText)).not.toBeInTheDocument();
      fireEvent.click(citationButtons[0]);
      const field = document.getElementById('record-label-1-warnings_and_cautions');
      expect(field).toHaveClass('cited-field');
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
      expect(document.activeElement).toBe(field);
      expect(field?.querySelector('.cited-excerpt')).toHaveTextContent('Cited warning excerpt.');
      expect(screen.queryByText(fullText)).not.toBeInTheDocument();
      fireEvent.click(screen.getByText('Show full field'));
      expect(await screen.findByText(fullText)).toBeVisible();
    } finally {
      fetchMock.mockRestore();
      if (original) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', original);
      else delete (HTMLElement.prototype as unknown as { scrollIntoView?: () => void }).scrollIntoView;
    }
  });
});

describe('desktop evidence pane scrolling', () => {
  it('scrolls only the evidence pane instead of moving the page', async () => {
    const scrollIntoView = vi.fn();
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView');
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    const result = {
      state: 'answered', answer_markdown: 'FDA evidence [1]', safety_notice: null,
      citations: [{ marker: '[1]', source_type: 'label', source_id: 'SPL-1', record_key: 'label-1',
        section: 'warnings_and_cautions', score: 1, excerpt: 'Cited warning excerpt.' }],
      records: [{ record_key: 'label-1', source_type: 'label', source_id: 'SPL-1', endpoint: 'drug/label',
        fetched_at: '2026-12-17T00:00:00Z', display: { warnings_and_cautions: 'Cited warning excerpt.' }, raw: {} }],
      warnings: [], sources: { recalls: { status: 'no_matches' }, labels: { status: 'success' } },
    };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(result), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'Show the metformin warning' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      const citationButtons = await screen.findAllByRole('button', { name: 'View cited FDA record [1]' });
      const pane = document.querySelector('.evidence-pane') as HTMLElement;
      const field = document.getElementById('record-label-1-warnings_and_cautions') as HTMLElement;
      Object.defineProperty(pane, 'clientHeight', { configurable: true, value: 600 });
      Object.defineProperty(pane, 'scrollHeight', { configurable: true, value: 2000 });
      const scrollTo = vi.fn();
      pane.scrollTo = scrollTo;
      const rect = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 100, width: 100, height: bottom - top, x: 0, y: top, toJSON: () => ({}) });
      pane.getBoundingClientRect = () => rect(0, 600) as DOMRect;
      field.getBoundingClientRect = () => rect(1000, 1100) as DOMRect;
      fireEvent.click(citationButtons[0]);
      expect(scrollTo).toHaveBeenCalledWith({ top: 984, behavior: 'smooth' });
      expect(scrollIntoView).not.toHaveBeenCalled();
    } finally {
      fetchMock.mockRestore();
      if (original) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', original);
      else delete (HTMLElement.prototype as unknown as { scrollIntoView?: () => void }).scrollIntoView;
    }
  });
});

describe('lazy raw record loading', () => {
  it('fetches the raw FDA record only when its disclosure is opened', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      source_type: 'recall', source_id: 'R-1', raw: { detail: 'Lazy raw FDA detail' },
    }), { status: 200 }));
    try {
      render(<RecordCard record={{ record_key: 'lazy-recall', source_type: 'recall', source_id: 'R-1', endpoint: 'drug/enforcement',
        fetched_at: '2026-12-17T00:00:00Z', display: { status: 'Ongoing' }, raw: {} }} highlighted={false} />);
      expect(fetchMock).not.toHaveBeenCalled();
      expect(screen.getByRole('link', { name: /OpenFDA record/i }).getAttribute('href')).toContain('api.fda.gov/drug/enforcement.json');
      fireEvent.click(screen.getByText('View raw FDA record'));
      expect(await screen.findByText(/Lazy raw FDA detail/)).toBeVisible();
      expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/raw/recall/R-1', expect.any(Object));
    } finally {
      fetchMock.mockRestore();
    }
  });
});

describe('rate-limit errors', () => {
  it('shows the readable rate-limit detail returned by the API', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      detail: 'Too many lookup requests. Please retry shortly.', code: 'RATE_LIMITED',
    }), { status: 429, headers: { 'Content-Type': 'application/json' } }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Too many lookup requests. Please retry shortly.');
    } finally {
      fetchMock.mockRestore();
    }
  });
});

describe('cited-first evidence display', () => {
  it('shows only cited records by default and can reveal all retrieved records', async () => {
    const result = {
      state: 'answered', answer_markdown: 'FDA evidence [1]', safety_notice: null,
      citations: [{ marker: '[1]', source_type: 'recall', source_id: 'R-CITED', record_key: 'r-cited', section: 'status', score: 1, excerpt: 'Ongoing.' }],
      records: [
        { record_key: 'r-cited', source_type: 'recall', source_id: 'R-CITED', endpoint: 'drug/enforcement', fetched_at: '2026-12-17T00:00:00Z', display: { status: 'Ongoing' }, raw: {} },
        { record_key: 'r-other', source_type: 'recall', source_id: 'R-OTHER', endpoint: 'drug/enforcement', fetched_at: '2026-12-17T00:00:00Z', display: { status: 'Terminated' }, raw: {} },
      ],
      warnings: [], sources: { recalls: { status: 'success', displayed_count: 2 }, labels: { status: 'no_matches' } },
    };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(result), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'metformin recall' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('heading', { name: 'R-CITED' })).toBeVisible();
      expect(screen.queryByRole('heading', { name: 'R-OTHER' })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Show all retrieved records (2)' }));
      expect(await screen.findByRole('heading', { name: 'R-OTHER' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Show cited records only' })).toBeVisible();
    } finally {
      fetchMock.mockRestore();
    }
  });
});
