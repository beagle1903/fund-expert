export function formatExportedAt(value) {
  return value ? value.replace('T', ' ').slice(0, 16) : 'UNKNOWN';
}

// Without a key the API skips the news pass, so its zero hits mean "not checked".
export function isNewsKeyMissing(newsMeta) {
  return newsMeta.enabled && newsMeta.key_present === false;
}

// Counts searches, not funds: one search covers every fund of a company.
// The failed count includes the searches that timed out.
export function describeFailedSearches(newsMeta) {
  const failed = newsMeta.searches_failed ?? 0;
  if (!newsMeta.enabled || failed === 0) {
    return null;
  }
  const total = newsMeta.searches_total;
  const timedOut = newsMeta.searches_timed_out;
  return {
    allFailed: failed === total,
    summary: `${failed} of ${total} ${total === 1 ? 'search' : 'searches'} failed`,
    timeoutNote: timedOut > 0 ? ` (${timedOut} timed out)` : '',
  };
}

export function describeSelectionWarning({ code, picked, requested }, maxRisk) {
  switch (code) {
    case 'empty_pool':
      return `No candidate funds${maxRisk ? ` rated ${maxRisk} or lower` : ''} were left to pick from, so the portfolio is empty.`;
    case 'partial_portfolio':
      return `Picked ${picked} of ${requested} requested funds, limited by ${maxRisk ? `the risk limit (${maxRisk} at most), ` : ''}the candidate pool or the strategy and sector caps.`;
    default:
      // A newer API can send a code this page does not know yet.
      return `Picked ${picked} of ${requested} requested funds (${code}).`;
  }
}
