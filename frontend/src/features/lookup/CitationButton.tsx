type Props = { marker: string; onClick: () => void };
export function CitationButton({ marker, onClick }: Props) {
  return <button type="button" className="citation-button" onClick={onClick} aria-label={`View cited FDA record ${marker}`}>{marker}</button>;
}
