import { Fragment, useState } from 'react';
import { AlertTriangle } from 'lucide-react';

import { HORIZON_OPTIONS } from '../config.js';
import { describeSelectionWarning } from '../utils/format.js';

const SIGNALS = [
  { key: 'return_contrib', label: 'Return', signed: false },
  { key: 'volume_contrib', label: 'Size', signed: false },
  { key: 'fee_contrib', label: 'Fee', signed: false },
  { key: 'momentum_contrib', label: 'Momentum', signed: false },
  { key: 'risk_penalty', label: 'Risk penalty', signed: true },
  { key: 'news_penalty', label: 'News penalty', signed: true },
];

function formatSignal(value, signed) {
  const magnitude = Math.abs(value).toFixed(4);
  if (!signed) {
    return magnitude;
  }
  return value === 0 ? magnitude : `−${magnitude}`;
}

const MISSING = '—';

const compactTry = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
});
const fullTry = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });

function isNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatPercent(value) {
  if (!isNumber(value)) {
    return MISSING;
  }
  const text = `${Math.abs(value).toFixed(2)}%`;
  return value < 0 ? `−${text}` : text;
}

function FundFigures({ fund, horizon }) {
  const periods = HORIZON_OPTIONS.find((option) => option.value === horizon)?.periods;
  const figures = [
    {
      key: 'horizon_return_pct',
      label: periods ? `Avg yearly return (${periods})` : 'Avg yearly return',
      value: formatPercent(fund.horizon_return_pct),
    },
    {
      key: 'management_fee_pct',
      label: 'Management fee',
      value: formatPercent(fund.management_fee_pct),
    },
    {
      key: 'aum_try',
      label: 'Fund size',
      value: isNumber(fund.aum_try) ? `TRY ${compactTry.format(fund.aum_try)}` : MISSING,
      title: isNumber(fund.aum_try) ? `TRY ${fullTry.format(fund.aum_try)}` : undefined,
    },
  ];
  return (
    <>
      <p className="score-breakdown-heading">Fund figures</p>
      <dl className="score-breakdown" aria-label="Fund figures">
        {figures.map((figure) => (
          <div key={figure.key}>
            <dt>{figure.label}</dt>
            <dd title={figure.title}>{figure.value}</dd>
          </div>
        ))}
      </dl>
      <p className="score-breakdown-note">
        Each period return is converted to a yearly rate, then averaged. Periods the fund lacks are left out.
      </p>
    </>
  );
}

function SelectionNote({ selection }) {
  if (selection?.mode !== 'llm') {
    return null;
  }
  const replaced = selection.replaced ?? [];
  return (
    <div className="portfolio-selection">
      <p>
        Picked and weighted by <strong>{selection.model}</strong> ({selection.provider})
        from a {selection.shortlist_size}-fund quant shortlist
        {selection.attempts > 1 ? ` after ${selection.attempts} attempts` : ''}.
      </p>
      {replaced.length > 0 ? (
        <p>
          Quant picks it left out:{' '}
          {replaced.map((fund) => fund.fon_kodu).join(', ')}.
        </p>
      ) : (
        <p>It kept the same funds as the quant picks.</p>
      )}
    </div>
  );
}

export default function PortfolioTable({ header, hitsForRender, selection, weighted }) {
  const [openCode, setOpenCode] = useState(null);

  return (
    <div className="glass-panel">
      <h3 className="section-heading">Selected Portfolio</h3>
      {header.founder && (
        <p className="portfolio-filter">Founder: {header.founder}</p>
      )}
      <SelectionNote selection={selection} />
      {header.warning && (
        <div className="portfolio-warning">
          <AlertTriangle size={16} />
          {describeSelectionWarning(
            header.warning,
            // The limit is a cause only when it removed funds.
            header.excluded_risk > 0 ? header.max_risk : null,
          )}
        </div>
      )}
      <div className="data-table-container">
        <table>
          <thead>
            <tr>
              <th>Fund</th>
              <th>Strategy</th>
              <th>Sector</th>
              <th>Weight</th>
              <th>Score</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {weighted.map((fund) => {
              const isOpen = openCode === fund.fon_kodu;
              return (
                <Fragment key={fund.fon_kodu}>
                  <tr>
                    <td>
                      <strong>{fund.fon_kodu}</strong> - {fund.fon_adi}
                      {hitsForRender?.[fund.fon_kodu] && (
                        <span
                          title="Penalized due to negative news"
                          className="news-marker"
                        >
                          📰
                        </span>
                      )}
                      {fund.reason && <p className="fund-reason">{fund.reason}</p>}
                    </td>
                    <td>
                      <span className="badge strategy">{fund.strategy}</span>
                    </td>
                    <td>
                      {fund.sector !== 'diversified' ? (
                        <span className="badge sector">{fund.sector}</span>
                      ) : (
                        <span className="diversified-label">DIVERSIFIED</span>
                      )}
                    </td>
                    <td>
                      <strong className="weight-value">{fund.display_weight_pct}%</strong>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="score-breakdown-toggle"
                        aria-expanded={isOpen}
                        aria-label={`Show score breakdown for ${fund.fon_kodu}`}
                        onClick={() =>
                          setOpenCode(isOpen ? null : fund.fon_kodu)
                        }
                      >
                        {fund.score?.toFixed(4)}
                      </button>
                    </td>
                    <td>{fund.risk ?? '—'}</td>
                  </tr>
                  {isOpen && fund.breakdown && (
                    <tr className="score-breakdown-row">
                      <td colSpan={6}>
                        <p className="score-breakdown-heading">Score contributions</p>
                        <dl className="score-breakdown" aria-label="Score contributions">
                          {SIGNALS.map((signal) => (
                            <div key={signal.key}>
                              <dt>{signal.label}</dt>
                              <dd className={signal.signed ? 'penalty' : undefined}>
                                {formatSignal(
                                  fund.breakdown[signal.key],
                                  signal.signed,
                                )}
                              </dd>
                            </div>
                          ))}
                        </dl>
                        <FundFigures fund={fund} horizon={header.horizon} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
