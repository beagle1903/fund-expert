import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import SummaryCards from './SummaryCards.jsx';

function renderNewsCard(newsMeta) {
  render(
    <SummaryCards
      header={{ candidate_kept: 90, candidate_total: 100, risk_level: 'medium' }}
      newsMeta={{ enabled: true, total_hits: 0, ...newsMeta }}
      snapshot={{ exported_at: '2026-05-02T11:02:13', source: 'legacy' }}
    />,
  );
  return screen.getByText('News Penalties').parentElement;
}

describe('SummaryCards news card', () => {
  it('shows only the count after a clean pass', () => {
    const card = renderNewsCard({
      key_present: true,
      searches_total: 12,
      searches_failed: 0,
      searches_timed_out: 0,
    });

    expect(card).toHaveTextContent(/^0News Penalties$/);
  });

  it('does not show a zero when every search failed', () => {
    const card = renderNewsCard({
      searches_total: 1,
      searches_failed: 1,
      searches_timed_out: 1,
    });

    expect(card).toHaveTextContent(/^N\/ANews Penalties1 of 1 search failed$/);
  });

  it('keeps the count and adds the failures after a partial pass', () => {
    const card = renderNewsCard({
      total_hits: 2,
      searches_total: 12,
      searches_failed: 5,
      searches_timed_out: 0,
    });

    expect(card).toHaveTextContent(/^2News Penalties5 of 12 searches failed$/);
  });

  it('shows a skipped pass instead of a zero when the key is missing', () => {
    const card = renderNewsCard({
      key_present: false,
      searches_total: 0,
      searches_failed: 0,
      searches_timed_out: 0,
    });

    expect(card).toHaveTextContent(/^SKIPPEDNews PenaltiesTAVILY_API_KEY is not set$/);
  });

  it('shows OFF when the pass did not run', () => {
    expect(renderNewsCard({ enabled: false, key_present: null })).toHaveTextContent(/^OFFNews Penalties$/);
  });
});
