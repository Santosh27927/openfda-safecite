import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { LookupPage } from '../features/lookup/LookupPage';

afterEach(cleanup);

describe('persistent legal notices', () => {
  it('shows the FDA attribution, independence, medical disclaimer, and contact link in the app footer', () => {
    render(<LookupPage />);
    expect(screen.getByText('Data provided by the U.S. Food and Drug Administration (https://open.fda.gov). SafeCite is independent and not endorsed by the FDA. Not medical advice—consult a healthcare professional.')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Contact' })).toHaveAttribute('href', '/contact.html');
  });

  it('shows the emergency notice before lookup submission', () => {
    render(<LookupPage />);
    expect(screen.getByText(/If this is a medical emergency, contact local emergency services immediately\./i)).toBeVisible();
    expect(screen.getByText(/Poison Help is 1-800-222-1222\./i)).toBeVisible();
  });
});
