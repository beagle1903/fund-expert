import { Activity, CalendarClock, Newspaper, ShieldAlert } from 'lucide-react';
import {
  describeFailedSearches,
  formatExportedAt,
  isNewsKeyMissing,
} from '../utils/format.js';

function getNewsValue(newsMeta, keyMissing, failedSearches) {
  if (!newsMeta.enabled) {
    return 'OFF';
  }
  if (keyMissing) {
    return 'SKIPPED';
  }
  return failedSearches?.allFailed ? 'N/A' : newsMeta.total_hits;
}

export default function SummaryCards({ header, newsMeta, snapshot }) {
  const failedSearches = describeFailedSearches(newsMeta);
  const keyMissing = isNewsKeyMissing(newsMeta);

  return (
    <div className="summary-cards">
      <div className="glass-panel stat-card">
        <Activity size={24} color="var(--accent-primary)" />
        <div className="stat-value">
          {header.candidate_kept} /{' '}
          {header.founder
            ? header.candidate_after_founder
            : header.candidate_total}
        </div>
        <div className="stat-label">Funds Evaluated</div>
        {header.investor_type === 'qualified' ? (
          <div className="stat-note">Serbest funds eligible</div>
        ) : header.excluded_qualified_only > 0 ? (
          <div className="stat-note">
            {header.excluded_qualified_only} Serbest{' '}
            {header.excluded_qualified_only === 1 ? 'fund' : 'funds'} excluded
            (qualified investors only)
          </div>
        ) : null}
      </div>
      <div className="glass-panel stat-card">
        <ShieldAlert size={24} color="var(--warning)" />
        <div className="stat-value">{header.risk_level.toUpperCase()}</div>
        <div className="stat-label">Target Risk</div>
        {header.max_risk && (
          <div className="stat-note">
            Rated {header.max_risk} or lower · {header.excluded_risk} higher or
            unrated {header.excluded_risk === 1 ? 'fund' : 'funds'} excluded
          </div>
        )}
      </div>
      <div className="glass-panel stat-card">
        <Newspaper
          size={24}
          color={newsMeta.enabled ? 'var(--danger)' : 'var(--text-secondary)'}
        />
        <div className="stat-value">
          {getNewsValue(newsMeta, keyMissing, failedSearches)}
        </div>
        <div className="stat-label">News Penalties</div>
        {keyMissing && (
          <div className="stat-note stat-note-warning">TAVILY_API_KEY is not set</div>
        )}
        {failedSearches && (
          <div className="stat-note stat-note-warning">{failedSearches.summary}</div>
        )}
      </div>
      <div className="glass-panel stat-card">
        <CalendarClock size={24} color="var(--accent-primary)" />
        <time className="stat-value stat-value-date" dateTime={snapshot.exported_at}>
          {formatExportedAt(snapshot.exported_at)}
        </time>
        <div className="stat-label">Data Exported · {snapshot.source}</div>
      </div>
    </div>
  );
}
