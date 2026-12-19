import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { LookupPage } from '../features/lookup/LookupPage';
import { PhotoLookup } from '../features/lookup/PhotoLookup';
import { isBareMedicationName } from '../features/lookup/medicationName';
import { extractImageText } from '../api/safecite';

vi.mock('../features/lookup/photoUtils', () => ({
  prepareImageForUpload: vi.fn(async () => ({ base64: 'aGVsbG8=', mimeType: 'image/jpeg' as const, previewUrl: 'data:image/jpeg;base64,aGVsbG8=' })),
}));

afterEach(cleanup);

describe('bare medication-name routing', () => {
  it('recognizes a bare medication name but not a question', () => {
    expect(isBareMedicationName('acetaminophen')).toBe(true);
    expect(isBareMedicationName('Tylenol PM')).toBe(true);
    expect(isBareMedicationName('What are the warnings for acetaminophen?')).toBe(false);
    expect(isBareMedicationName('Show acetaminophen recalls')).toBe(false);
    expect(isBareMedicationName('I am tired')).toBe(false);
    expect(isBareMedicationName('my head hurts')).toBe(false);
    expect(isBareMedicationName('metformin and aspirin')).toBe(false);
    expect(isBareMedicationName('metformin with aspirin')).toBe(false);
    expect(isBareMedicationName('metformin/aspirin')).toBe(false);
  });

  it('uses the direct OpenFDA route, shows labels first, and offers recalls', async () => {
    const response = {
      state: 'evidence_only', citations: [], warnings: [], resolved_medication: 'acetaminophen',
      sources: { recalls: { status: 'success', displayed_count: 1 }, labels: { status: 'success', displayed_count: 1 } },
      records: [
        { record_key: 'label-1', source_type: 'label', source_id: 'SPL-1', endpoint: 'drug/label', fetched_at: '2026-12-18T00:00:00Z', display: {}, raw: {} },
        { record_key: 'recall-1', source_type: 'recall', source_id: 'R-1', endpoint: 'drug/enforcement', fetched_at: '2026-12-18T00:00:00Z', display: {}, raw: {} },
      ],
    };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(response), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'acetaminophen' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('heading', { name: 'SPL-1' })).toBeVisible();
      expect(screen.queryByRole('heading', { name: 'R-1' })).not.toBeInTheDocument();
      expect(screen.getByText(/Do you also want recall records\?/i)).toBeVisible();
      fireEvent.click(screen.getByRole('button', { name: /show recall records too \(1\)/i }));
      expect(await screen.findByRole('heading', { name: 'R-1' })).toBeVisible();
      const recordHeadings = screen.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent);
      expect(recordHeadings).toEqual(['SPL-1', 'R-1']);
      expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/evidence', expect.objectContaining({ body: '{"medication_name":"acetaminophen","include_raw":false}' }));
    } finally {
      fetchMock.mockRestore();
    }
  });
});

describe('photo lookup', () => {
  it('does not offer recall expansion when only label records exist', async () => {
    const response = {
      state: 'evidence_only', citations: [], warnings: [], resolved_medication: 'acetaminophen',
      sources: { recalls: { status: 'no_matches', displayed_count: 0 }, labels: { status: 'success', displayed_count: 1 } },
      records: [
        { record_key: 'label-only', source_type: 'label', source_id: 'SPL-ONLY', endpoint: 'drug/label', fetched_at: '2026-12-18T00:00:00Z', display: {}, raw: {} },
      ],
    };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(response), { status: 200 }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'acetaminophen' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(await screen.findByRole('heading', { name: 'SPL-ONLY' })).toBeVisible();
      expect(screen.queryByRole('button', { name: /show recall records/i })).not.toBeInTheDocument();
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('uses the direct-search loading copy for a bare medication name', async () => {
    let resolveFetch!: (response: Response) => void;
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise((resolve) => { resolveFetch = resolve; }));
    try {
      render(<LookupPage />);
      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'acetaminophen' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(screen.getAllByRole('status').some((status) => status.textContent?.includes('Searching FDA records…') && !status.textContent.includes('checking source relevance'))).toBe(true);
      resolveFetch(new Response(JSON.stringify({
        state: 'no_matches', citations: [], warnings: [], sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } }, records: [],
      }), { status: 200 }));
      expect(await screen.findByText('No matching records found')).toBeVisible();
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('rejects malformed image extraction response shapes', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      text: 'ACETAMINOPHEN', candidates: [123], warnings: [],
    }), { status: 200 }));
    try {
      await expect(extractImageText('aGVsbG8=', 'image/jpeg', true)).rejects.toThrow(/invalid image extraction details/i);
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('shows the backend no-printed-text detail for a 422 image response', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      detail: 'No printed package text was found. Upload a photo of the medication label; SafeCite does not identify pills by appearance.',
      code: 'IMAGE_NO_PRINTED_TEXT',
    }), { status: 422, headers: { 'Content-Type': 'application/json' } }));
    try {
      await expect(extractImageText('aGVsbG8=', 'image/jpeg', true)).rejects.toThrow(/No printed package text was found/i);
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('requires explicit consent before reading a photo', async () => {
    const onConfirm = vi.fn();
    render(<PhotoLookup onConfirm={onConfirm} />);
    expect(screen.getByText(/photo is sent to Fireworks AI for text extraction/i)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Add photo' })).toHaveClass('primary-button');
    const input = document.getElementById('photo-input') as HTMLInputElement as HTMLInputElement;
    const file = new File(['fake-image'], 'package.jpg', { type: 'image/jpeg' });
    fireEvent.change(input, { target: { files: [file] } });
    const checkbox = await screen.findByRole('checkbox');
    expect(screen.getByRole('button', { name: 'Change photo' })).toHaveClass('secondary-button');
    const readButton = await screen.findByRole('button', { name: /read printed text/i });
    expect(readButton).toBeDisabled();
    fireEvent.click(checkbox);
    expect(readButton).toBeEnabled();
  });

  it('photo confirmation supersedes an in-flight text lookup instead of showing stale results', async () => {
    let resolveImage!: (response: Response) => void;
    let resolveMain!: (response: Response) => void;
    let resolveEvidence!: (response: Response) => void;
    const imagePromise = new Promise<Response>((resolve) => { resolveImage = resolve; });
    const mainPromise = new Promise<Response>((resolve) => { resolveMain = resolve; });
    const evidencePromise = new Promise<Response>((resolve) => { resolveEvidence = resolve; });
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/v1/safecite/image') return imagePromise;
      if (url === '/api/v1/safecite/lookup') return mainPromise;
      if (url === '/api/v1/safecite/evidence') return evidencePromise;
      return Promise.reject(new Error(`Unexpected URL ${url}`));
    });
    try {
      render(<LookupPage />);
      const input = document.getElementById('photo-input') as HTMLInputElement;
      fireEvent.change(input, { target: { files: [new File(['image'], 'package.jpg', { type: 'image/jpeg' })] } });
      fireEvent.click(await screen.findByRole('checkbox'));
      fireEvent.click(screen.getByRole('button', { name: /read printed text/i }));

      fireEvent.change(screen.getByLabelText(/medication question/i), { target: { value: 'Show a recall reason for metformin' } });
      fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
      expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/lookup', expect.anything());

      resolveImage(new Response(JSON.stringify({ text: 'ACETAMINOPHEN', candidates: ['acetaminophen'], warnings: [] }), { status: 200 }));
      expect(await screen.findByText('Printed text found')).toBeVisible();
      const photoSection = screen.getByText('Printed text found').closest('.photo-extraction') as HTMLElement;
      fireEvent.click(within(photoSection).getByRole('button', { name: 'Search FDA records' }));

      expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/evidence', expect.objectContaining({
        body: '{"medication_name":"acetaminophen","include_raw":false}',
      }));
      resolveEvidence(new Response(JSON.stringify({
        state: 'evidence_only', citations: [], warnings: [], resolved_medication: 'acetaminophen',
        sources: { recalls: { status: 'no_matches', displayed_count: 0 }, labels: { status: 'success', displayed_count: 1 } },
        records: [{ record_key: 'photo-label', source_type: 'label', source_id: 'SPL-PHOTO', endpoint: 'drug/label', fetched_at: '2026-12-18T00:00:00Z', display: {}, raw: {} }],
      }), { status: 200 }));
      expect(await screen.findByRole('heading', { name: 'SPL-PHOTO' })).toBeVisible();

      resolveMain(new Response(JSON.stringify({
        state: 'no_matches', citations: [], records: [], warnings: [], message: 'Stale metformin lookup',
        sources: { recalls: { status: 'no_matches' }, labels: { status: 'no_matches' } },
      }), { status: 200 }));
      await waitFor(() => expect(screen.queryByText('Stale metformin lookup')).not.toBeInTheDocument());
      expect(screen.getByRole('heading', { name: 'SPL-PHOTO' })).toBeVisible();
    } finally {
      fetchMock.mockRestore();
    }
  });

  it('shows extracted text, lets the user confirm a candidate, and searches OpenFDA', async () => {
    const onConfirm = vi.fn();
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      text: 'ACETAMINOPHEN 500 mg', candidates: ['acetaminophen'], warnings: ['Confirm the medication.'],
    }), { status: 200 }));
    render(<PhotoLookup onConfirm={onConfirm} />);
    const input = document.getElementById('photo-input') as HTMLInputElement as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(['image'], 'package.jpg', { type: 'image/jpeg' })] } });
    fireEvent.click(await screen.findByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: /read printed text/i }));
    expect(await screen.findByText('ACETAMINOPHEN 500 mg')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'acetaminophen' }));
    fireEvent.click(screen.getByRole('button', { name: /search fda records/i }));
    expect(onConfirm).toHaveBeenCalledWith('acetaminophen');
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/safecite/image', expect.objectContaining({
      body: JSON.stringify({ image_base64: 'aGVsbG8=', mime_type: 'image/jpeg', consent: true }),
    }));
    fetchMock.mockRestore();
  });
});
