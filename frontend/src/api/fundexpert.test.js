import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  generatePortfolio,
  getBuildProfile,
  getFounders,
  getSelectionRules,
  resetSelectionRules,
  updateBuildProfile,
  updateSelectionRules,
} from './fundexpert.js';

const { signal } = new AbortController();

const CALLS = [
  ['generatePortfolio', () => generatePortfolio({ n: 8 }, { signal })],
  ['getFounders', () => getFounders('tefas', 'open', 'retail', { signal })],
  ['getSelectionRules', () => getSelectionRules({ signal })],
  ['updateSelectionRules', () => updateSelectionRules({}, { signal })],
  ['resetSelectionRules', () => resetSelectionRules({ signal })],
  ['getBuildProfile', () => getBuildProfile({ signal })],
  ['updateBuildProfile', () => updateBuildProfile({}, { signal })],
];

function respond(status, json) {
  fetch.mockResolvedValue({ ok: status < 400, status, json });
}

describe('API client errors', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each([
    ['a string detail', 404, { detail: 'No such fund.' }, 'No such fund.'],
    [
      'a structured detail',
      503,
      { detail: { code: 'LLM_KEY_MISSING', message: 'Set the API key.' } },
      'Set the API key.',
    ],
    [
      'a validation list, skipping entries without a message',
      422,
      { detail: [{ msg: 'n is too large.' }, null, { msg: '' }, { msg: 'Bad universe.' }] },
      'n is too large. Bad universe.',
    ],
    ['an empty validation list', 422, { detail: [] }, 'Request failed with status 422.'],
    [
      'a structured detail without a message',
      500,
      { detail: { code: 'UNKNOWN' } },
      'Request failed with status 500.',
    ],
    ['a body without detail', 500, {}, 'Request failed with status 500.'],
    ['a null body', 500, null, 'Request failed with status 500.'],
  ])('reads the message from %s', async (_name, status, body, message) => {
    respond(status, () => Promise.resolve(body));

    const error = await getSelectionRules().catch((reason) => reason);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ name: 'ApiError', message, status });
  });

  it.each(CALLS)('%s reports the status when the error body is not JSON', async (_name, call) => {
    respond(502, () => Promise.reject(new SyntaxError('Unexpected token <')));

    const error = await call().catch((reason) => reason);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ message: 'Request failed with status 502.', status: 502 });
  });

  it.each(CALLS)('%s passes the abort signal to fetch', async (_name, call) => {
    respond(200, () => Promise.resolve({ founders: [] }));

    await call();

    expect(fetch.mock.calls[0][1].signal).toBe(signal);
  });

  it.each(CALLS)('%s passes a network failure through unchanged', async (_name, call) => {
    const failure = new TypeError('Failed to fetch');
    fetch.mockRejectedValue(failure);

    await expect(call()).rejects.toBe(failure);
  });
});
