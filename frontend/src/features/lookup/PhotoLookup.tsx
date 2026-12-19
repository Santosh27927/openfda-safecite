import { useEffect, useRef, useState, type ChangeEvent } from 'react';
import { extractImageText } from '../../api/safecite';
import { prepareImageForUpload } from './photoUtils';

type Props = { onConfirm: (medicationName: string) => void; disabled?: boolean };

export function PhotoLookup({ onConfirm, disabled = false }: Props) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [prepared, setPrepared] = useState<Awaited<ReturnType<typeof prepareImageForUpload>> | null>(null);
  const [consent, setConsent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [extractedText, setExtractedText] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [selectedMedication, setSelectedMedication] = useState('');
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => () => controllerRef.current?.abort(), []);

  async function selectFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setError(null);
    setExtractedText(null);
    setCandidates([]);
    setWarnings([]);
    setSelectedMedication('');
    setConsent(false);
    try {
      setPrepared(await prepareImageForUpload(file));
    } catch (err) {
      setPrepared(null);
      setError(err instanceof Error ? err.message : 'Could not read the selected image.');
    }
  }

  async function submit() {
    if (!prepared || !consent || loading) return;
    controllerRef.current?.abort();
    controllerRef.current = new AbortController();
    setLoading(true);
    setError(null);
    setExtractedText(null);
    setCandidates([]);
    setWarnings([]);
    try {
      const result = await extractImageText(prepared.base64, prepared.mimeType, true, controllerRef.current.signal);
      setExtractedText(result.text);
      setCandidates(result.candidates);
      setWarnings(result.warnings);
      setSelectedMedication(result.candidates[0] ?? '');
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        setError(err instanceof Error ? err.message : 'Could not read the medication package.');
      }
    } finally {
      setLoading(false);
    }
  }

  function confirm() {
    const value = selectedMedication.trim();
    if (!value) return;
    onConfirm(value);
    setPrepared(null);
    setConsent(false);
    setExtractedText(null);
    setCandidates([]);
    setWarnings([]);
    setSelectedMedication('');
    setError(null);
  }

  function reset() {
    controllerRef.current?.abort();
    setPrepared(null);
    setConsent(false);
    setExtractedText(null);
    setCandidates([]);
    setWarnings([]);
    setSelectedMedication('');
    setError(null);
  }

  return <section className="photo-lookup-card" aria-label="Photo lookup">
    <div className="eyebrow">PHOTO LOOKUP · OPTIONAL</div>
    <h2>Capture a medication package</h2>
    <p className="photo-note">This feature reads printed text from a medication strip or bottle. It does not identify pills by appearance and is not medical advice.</p>
    <p className="privacy-note">Privacy notice: if you continue, this photo is sent to Fireworks AI for text extraction through its Nexus service, which may route it to an available model. SafeCite does not store it. Do not include people, names, prescription numbers, or other personal information.</p>
    <div className="photo-actions">
      <input ref={inputRef} id="photo-input" type="file" accept="image/*" capture="environment" onChange={selectFile} disabled={disabled || loading} />
      <button type="button" className={prepared ? 'secondary-button' : 'primary-button'} onClick={() => inputRef.current?.click()} disabled={disabled || loading}>{prepared ? 'Change photo' : 'Add photo'}</button>
      {prepared && <button type="button" className="secondary-button" onClick={reset} disabled={loading}>Remove photo</button>}
    </div>
    {prepared && <img className="photo-preview" src={prepared.previewUrl} alt="Selected medication package preview" />}
    {prepared && <label className="consent-label">
      <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.currentTarget.checked)} disabled={loading} />
      <span>I understand this photo will be sent to Fireworks AI for text extraction. I will confirm the medication before searching FDA records.</span>
    </label>}
    {prepared && <button type="button" className="primary-button" onClick={submit} disabled={!consent || loading}>{loading ? 'Reading package…' : 'Read printed text'}</button>}
    {error && <p className="error-card" role="alert">{error}</p>}
    {extractedText && <div className="photo-extraction">
      <h3>Printed text found</h3>
      <pre>{extractedText}</pre>
      {candidates.length > 0 && <div className="candidate-list" aria-label="Photo-extracted medication candidates">
        {candidates.map((candidate) => <button key={candidate} type="button" onClick={() => setSelectedMedication(candidate)}>{candidate}</button>)}
      </div>}
      <label htmlFor="photo-medication">Confirm the medication name</label>
      <input id="photo-medication" value={selectedMedication} onChange={(event) => setSelectedMedication(event.target.value)} maxLength={100} />
      <button type="button" className="primary-button" onClick={confirm} disabled={!selectedMedication.trim()}>Search FDA records</button>
      {warnings.map((warning) => <p key={warning} className="privacy-note">{warning}</p>)}
    </div>}
  </section>;
}
