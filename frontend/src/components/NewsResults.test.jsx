import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import NewsResults from './NewsResults.jsx';

const hit = {
  title: 'Regulator announces a penalty',
  url: 'https://example.com/news',
  source: 'example.com',
};

describe('NewsResults', () => {
  it('renders surviving and displaced news hits', () => {
    render(
      <NewsResults
        hitsForRender={{ AAA: [hit] }}
        newsMeta={{
          enabled: true,
          total_hits: 2,
          displaced: [
            {
              fon_kodu: 'BBB',
              fon_adi: 'BETA FON',
              score_pre: 0.8,
              score_post: 0.6,
              hits: [{ ...hit, url: 'https://example.com/other' }],
            },
          ],
        }}
      />,
    );

    expect(screen.getByText('Surviving Hits (Portföyde Kaldı)')).toBeInTheDocument();
    expect(screen.getByText('Dropped Hits (Portföyden Düşen)')).toBeInTheDocument();
    expect(screen.getByText('BBB - BETA FON')).toBeInTheDocument();
    expect(screen.getAllByText('Regulator announces a penalty')).toHaveLength(2);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('renders nothing after a clean pass', () => {
    const { container } = render(
      <NewsResults
        hitsForRender={{}}
        newsMeta={{
          enabled: true,
          key_present: true,
          total_hits: 0,
          searches_total: 12,
          searches_failed: 0,
          searches_timed_out: 0,
          displaced: [],
        }}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('warns when every search failed, even without hits', () => {
    render(
      <NewsResults
        hitsForRender={{}}
        newsMeta={{
          enabled: true,
          total_hits: 0,
          searches_total: 12,
          searches_failed: 12,
          searches_timed_out: 0,
          displaced: [],
        }}
      />,
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      '12 of 12 searches failed. No fund in this portfolio was checked for negative news.',
    );
  });

  it('shows failed and timed-out searches next to the hits that arrived', () => {
    render(
      <NewsResults
        hitsForRender={{ AAA: [hit] }}
        newsMeta={{
          enabled: true,
          total_hits: 1,
          searches_total: 12,
          searches_failed: 5,
          searches_timed_out: 3,
          displaced: [],
        }}
      />,
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      '5 of 12 searches failed (3 timed out). Funds covered by a failed search were not checked for negative news.',
    );
    expect(screen.getByText('AAA')).toBeInTheDocument();
  });

  it('says the pass was skipped when the key is missing', () => {
    render(
      <NewsResults
        hitsForRender={{}}
        newsMeta={{
          enabled: true,
          key_present: false,
          total_hits: 0,
          searches_total: 0,
          searches_failed: 0,
          searches_timed_out: 0,
          displaced: [],
        }}
      />,
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      'News pass skipped: TAVILY_API_KEY is not set. No fund in this portfolio was checked for negative news.',
    );
  });

  it('renders nothing when the news pass is disabled', () => {
    const { container } = render(
      <NewsResults
        hitsForRender={{}}
        newsMeta={{ enabled: false, total_hits: 0, displaced: [] }}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });
});
