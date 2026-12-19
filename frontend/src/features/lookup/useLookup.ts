import { useCallback, useEffect, useRef, useState } from 'react';
import { lookup, lookupEvidence } from '../../api/safecite';
import type { LookupResponse } from '../../types/safecite';

type LookupInput = { query: string; selectedMedication?: string; selectionToken?: string } | { medicationName: string };

export function useLookup() {
  const [response, setResponse] = useState<LookupResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [pendingSearch, setPendingSearch] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelled, setCancelled] = useState(false);
  const sequence = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const loadingRef = useRef(false);
  useEffect(() => () => controller.current?.abort(), []);
  const reset = useCallback(() => {
    sequence.current += 1;
    controller.current?.abort();
    controller.current = null;
    loadingRef.current = false;
    setLoading(false); setPendingSearch(null); setError(null); setResponse(null); setCancelled(false);
  }, []);
  const submit = useCallback(async (input: LookupInput) => {
    const current = ++sequence.current;
    controller.current?.abort();
    controller.current = new AbortController();
    loadingRef.current = true;
    setPendingSearch('query' in input ? input.query.trim() : input.medicationName.trim());
    setLoading(true); setError(null); setResponse(null); setCancelled(false);
    try {
      const signal = controller.current.signal;
      const result = 'medicationName' in input
        ? await lookupEvidence(input.medicationName, signal)
        : await lookup(input.query, signal, input.selectedMedication, input.selectionToken);
      if (current === sequence.current) setResponse(result);
    } catch (err) {
      if (current === sequence.current && !(err instanceof DOMException && err.name === 'AbortError')) setError(err instanceof Error ? err.message : 'Lookup failed.');
    } finally {
      if (current === sequence.current) { loadingRef.current = false; setLoading(false); setPendingSearch(null); }
    }
  }, []);
  const cancel = useCallback(() => {
    if (!loadingRef.current) return;
    sequence.current += 1;
    loadingRef.current = false;
    controller.current?.abort(); controller.current = null;
    setLoading(false); setPendingSearch(null); setError(null); setCancelled(true);
  }, []);
  return { response, loading, pendingSearch, error, cancelled, submit, reset, cancel };
}
