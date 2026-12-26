export class ApiError extends Error {
  constructor(message, status, code = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

function validationMessage(detail) {
  if (!Array.isArray(detail)) {
    return null;
  }
  const messages = detail
    .map((item) => item?.msg)
    .filter((message) => typeof message === 'string' && message.length > 0);
  return messages.length > 0 ? messages.join(' ') : null;
}

export function extractApiError(payload, response) {
  const detail = payload?.detail;
  if (typeof detail === 'string') {
    return detail;
  }
  if (detail && typeof detail.message === 'string') {
    return detail.message;
  }
  return validationMessage(detail) || `Request failed with status ${response.status}.`;
}

export async function generatePortfolio(config, { signal } = {}) {
  const response = await fetch('/api/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
    signal,
  });

  let payload;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    throw new ApiError(extractApiError(payload, response), response.status);
  }
  return payload;
}

export async function getFounders(universe, fundScope, investorType, { signal } = {}) {
  const query = new URLSearchParams({
    universe,
    fund_scope: fundScope,
    investor_type: investorType,
  });
  const response = await fetch(`/api/founders?${query}`, { signal });

  let payload;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    throw new ApiError(extractApiError(payload, response), response.status);
  }
  return payload.founders;
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);

  let payload;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    throw new ApiError(
      extractApiError(payload, response),
      response.status,
      payload?.detail?.code,
    );
  }
  return payload;
}

export function getSelectionRules({ signal } = {}) {
  return requestJson('/api/selection-rules', { signal });
}

export function updateSelectionRules(rules, { signal } = {}) {
  return requestJson('/api/selection-rules', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(rules),
    signal,
  });
}

export function resetSelectionRules({ signal } = {}) {
  return requestJson('/api/selection-rules', { method: 'DELETE', signal });
}

export function getBuildProfile({ signal } = {}) {
  return requestJson('/api/build-profile', { signal });
}

export function updateBuildProfile(profile, { signal } = {}) {
  return requestJson('/api/build-profile', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
    signal,
  });
}
