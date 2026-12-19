const NON_MEDICATION_WORDS = new Set([
  'i', 'me', 'my', 'mine', 'you', 'your', 'yours', 'he', 'him', 'his', 'she', 'her', 'hers',
  'it', 'its', 'we', 'us', 'our', 'ours', 'they', 'them', 'their', 'theirs', 'this', 'that',
  'these', 'those', 'am', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has',
  'had', 'do', 'does', 'did', 'feel', 'feels', 'felt', 'hurt', 'hurts', 'need', 'needs',
  'want', 'wants', 'take', 'takes', 'taking', 'took', 'help', 'helps',
  'and', 'or', 'plus', 'with', 'vs', 'versus',
]);

const QUESTION_WORDS = new Set([
  'what', 'why', 'how', 'when', 'where', 'which', 'who', 'show', 'tell', 'is', 'are',
  'was', 'were', 'does', 'do', 'can', 'could', 'should', 'would', 'recall', 'recalled',
  'recalls', 'label', 'labels', 'labeling', 'labelling', 'warning', 'warnings', 'side',
  'effects', 'interaction', 'interactions', 'dose', 'dosage', 'used', 'uses', 'ingredients',
]);

export function isBareMedicationName(text: string): boolean {
  const value = text.trim();
  if (!value || value.length > 60) return false;
  if (/[?]/.test(value) || /[,&+/]/.test(value)) return false;
  const words = value.split(/\s+/).filter(Boolean);
  if (words.length === 0 || words.length > 3) return false;
  return words.every((word) => {
    const normalized = word.replace(/[^A-Za-z0-9-]/g, '');
    if (!normalized) return false;
    const lower = normalized.toLowerCase();
    return !QUESTION_WORDS.has(lower) && !NON_MEDICATION_WORDS.has(lower);
  });
}
