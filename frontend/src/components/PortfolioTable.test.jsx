import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import PortfolioTable from './PortfolioTable.jsx';

const weighted = [
  {
    fon_kodu: 'AAA',
    fon_adi: 'ALPHA FON',
    strategy: 'mixed',
    sector: 'diversified',
    display_weight_pct: 100,
    score: 0.55,
    risk: 4,
    horizon_return_pct: 28.2,
    management_fee_pct: 1.5,
    aum_try: 34848271.36,
    breakdown: {
      return_contrib: 0.4,
      volume_contrib: 0.2,
      fee_contrib: 0.15,
      momentum_contrib: 0.1,
      risk_penalty: 0.1,
      news_penalty: 0.2,
    },
  },
];

const header = {
  founder: null,
  horizon: 'medium',
  warning: null,
};

describe('PortfolioTable', () => {
  it('lets the user inspect per-signal score contributions', async () => {
    const user = userEvent.setup();
    render(
      <PortfolioTable header={header} hitsForRender={{}} weighted={weighted} />,
    );

    expect(screen.getByText('0.5500')).toBeInTheDocument();
    expect(screen.queryByText('Return')).not.toBeInTheDocument();

    await user.click(
      screen.getByRole('button', { name: /show score breakdown for AAA/i }),
    );

    expect(screen.getByText('Return')).toBeInTheDocument();
    expect(screen.getByText('0.4000')).toBeInTheDocument();
    expect(screen.getByText('Size')).toBeInTheDocument();
    expect(screen.getByText('Fee')).toBeInTheDocument();
    expect(screen.getByText('Momentum')).toBeInTheDocument();
    expect(screen.getByText('Risk penalty')).toBeInTheDocument();
    expect(screen.getByText('News penalty')).toBeInTheDocument();
    expect(screen.getByText('−0.2000')).toBeInTheDocument();
  });

  it.each([
    [
      'empty_pool',
      0,
      'No candidate funds were left to pick from, so the portfolio is empty.',
    ],
    [
      'partial_portfolio',
      2,
      'Picked 2 of 8 requested funds, limited by the candidate pool or the strategy and sector caps.',
    ],
    ['code_from_a_newer_api', 3, 'Picked 3 of 8 requested funds (code_from_a_newer_api).'],
  ])('words the %s selection warning in English', (code, picked, text) => {
    render(
      <PortfolioTable
        header={{ ...header, warning: { code, picked, requested: 8 } }}
        hitsForRender={{}}
        weighted={picked === 0 ? [] : weighted}
      />,
    );

    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it.each([
    [
      'empty_pool',
      0,
      'No candidate funds rated 3 or lower were left to pick from, so the portfolio is empty.',
    ],
    [
      'partial_portfolio',
      2,
      'Picked 2 of 8 requested funds, limited by the risk limit (3 at most), the candidate pool or the strategy and sector caps.',
    ],
  ])('names the risk limit in the %s warning', (code, picked, text) => {
    render(
      <PortfolioTable
        header={{
          ...header,
          max_risk: 3,
          excluded_risk: 4,
          warning: { code, picked, requested: 8 },
        }}
        hitsForRender={{}}
        weighted={picked === 0 ? [] : weighted}
      />,
    );

    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it('does not blame a risk limit that removed no fund', () => {
    render(
      <PortfolioTable
        header={{
          ...header,
          max_risk: 5,
          excluded_risk: 0,
          warning: { code: 'partial_portfolio', picked: 1, requested: 8 },
        }}
        hitsForRender={{}}
        weighted={weighted}
      />,
    );

    expect(screen.getByText(/^Picked 1 of 8/)).not.toHaveTextContent('risk limit');
  });

  it('shows LLM reasons and the quant picks it left out', () => {
    render(
      <PortfolioTable
        header={header}
        hitsForRender={{}}
        selection={{
          mode: 'llm',
          provider: 'openrouter',
          model: 'vendor/model',
          attempts: 2,
          shortlist_size: 24,
          replaced: [{ fon_kodu: 'ZZZ', fon_adi: 'ZED FON' }],
          added: [],
        }}
        weighted={[{ ...weighted[0], reason: 'Low fee and steady returns.' }]}
      />,
    );

    expect(screen.getByText('Low fee and steady returns.')).toBeInTheDocument();
    expect(screen.getByText('vendor/model')).toBeInTheDocument();
    expect(screen.getByText(/24-fund quant shortlist after 2 attempts/)).toBeInTheDocument();
    expect(screen.getByText('Quant picks it left out: ZZZ.')).toBeInTheDocument();
  });

  it('shows no LLM note for quant picks', () => {
    render(
      <PortfolioTable
        header={header}
        hitsForRender={{}}
        selection={{ mode: 'quant' }}
        weighted={weighted}
      />,
    );
    expect(screen.queryByText(/quant shortlist/)).not.toBeInTheDocument();
  });

  it('shows the raw return, fee, and fund size next to the breakdown', async () => {
    const user = userEvent.setup();
    render(
      <PortfolioTable header={header} hitsForRender={{}} weighted={weighted} />,
    );

    expect(screen.queryByText('Avg yearly return (6M & 1Y)')).not.toBeInTheDocument();

    await user.click(
      screen.getByRole('button', { name: /show score breakdown for AAA/i }),
    );

    expect(screen.getByText('Score contributions')).toBeInTheDocument();
    expect(screen.getByText('Fund figures')).toBeInTheDocument();
    expect(screen.getByText('Avg yearly return (6M & 1Y)').nextSibling).toHaveTextContent(
      '28.20%',
    );
    expect(screen.getByText(/converted to a yearly rate/)).toBeInTheDocument();
    expect(screen.getByText('Management fee').nextSibling).toHaveTextContent('1.50%');
    const size = screen.getByText('Fund size').nextSibling;
    expect(size).toHaveTextContent('TRY 34.8M');
    expect(size).toHaveAttribute('title', 'TRY 34,848,271');
  });

  it('renders a dash for each missing figure', async () => {
    const user = userEvent.setup();
    const missing = {
      ...weighted[0],
      horizon_return_pct: null,
      management_fee_pct: undefined,
      aum_try: null,
    };
    render(
      <PortfolioTable header={header} hitsForRender={{}} weighted={[missing]} />,
    );

    await user.click(
      screen.getByRole('button', { name: /show score breakdown for AAA/i }),
    );

    for (const label of ['Avg yearly return (6M & 1Y)', 'Management fee', 'Fund size']) {
      expect(screen.getByText(label).nextSibling).toHaveTextContent(/^—$/);
    }
  });

  it('labels a negative return with a minus sign and no horizon periods', async () => {
    const user = userEvent.setup();
    render(
      <PortfolioTable
        header={{ ...header, horizon: undefined }}
        hitsForRender={{}}
        weighted={[{ ...weighted[0], horizon_return_pct: -3.456 }]}
      />,
    );

    await user.click(
      screen.getByRole('button', { name: /show score breakdown for AAA/i }),
    );

    expect(screen.getByText('Avg yearly return').nextSibling).toHaveTextContent('−3.46%');
  });
});
