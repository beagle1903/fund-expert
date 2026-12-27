import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./components/AllocationChart.jsx', () => ({
  default: () => <div>Allocation chart</div>,
}));

import App from './App.jsx';

const responseBody = {
  weighted: [
    {
      fon_kodu: 'AAA',
      fon_adi: 'ALPHA FON',
      strategy: 'mixed',
      sector: 'diversified',
      display_weight_pct: 100,
      score: 0.7123,
      risk: 4,
      breakdown: {
        return_contrib: 0.4,
        volume_contrib: 0.2,
        fee_contrib: 0.15,
        momentum_contrib: 0.1,
        risk_penalty: 0.1377,
        news_penalty: 0,
      },
    },
  ],
  header: {
    timestamp: '2026-07-26T12:00:00',
    universe: 'tefas',
    candidate_total: 3,
    candidate_after_founder: 3,
    candidate_kept: 3,
    founder: null,
    horizon: 'medium',
    risk_level: 'medium',
    volume_priority: 'medium',
    fee_priority: 'medium',
    momentum_priority: 'medium',
    n: 8,
    warning: null,
    excluded_horizon: 0,
  },
  hits_for_render: {},
  news_meta: {
    enabled: false,
    key_present: null,
    top_k: null,
    total_hits: 0,
    searches_total: 0,
    searches_failed: 0,
    searches_timed_out: 0,
    displaced: [],
  },
  data_snapshot: {
    universe: 'tefas',
    bundle_id: 'bundle-1',
    source: 'legacy',
    exported_at: '2026-05-02T11:02:13',
    imported_at: null,
    row_count: 3,
  },
};

const selectionRulesBody = {
  bucket_rules: [
    { keyword: 'HİSSE SENEDİ', category: 'equity' },
    { keyword: 'DEĞİŞKEN', category: 'mixed' },
  ],
  sector_rules: [{ keyword: 'TEKNOLOJİ', category: 'tech' }],
  exclusion_rules: ['OKS'],
};

const buildProfileBody = {
  profile: {
    schema_version: '1.0',
    profile_id: 'burhan-medium-high-60d',
    universe: 'tefas',
    risk_tolerance: 'medium_high',
    allowed_risk_values: [4, 5, 6],
    holding_period_days: 60,
    fund_count: 6,
    metric_weights: {
      return: 1,
      current_aum: 0.1,
      aum_growth: 0.45,
      units_growth: 0.6,
      management_fee: 0,
    },
    risk_penalty_weight: 0.1,
    exclude_missing_risk: true,
    exclude_qualified_investor_funds: true,
    new_fund_policy: {
      definition: 'missing_1y_return',
      growth_treatment: 'neutral',
    },
    growth_winsorization: {
      lower_quantile: 0.05,
      upper_quantile: 0.95,
    },
    diversification: {
      max_per_strategy: 2,
      max_per_sector: 2,
    },
    market_context: {
      enabled: true,
      lookback_days: 7,
      selection_influence: 'qualitative_overlay',
      source_ids: ['garanti_bbva_yatirim'],
    },
    audit: {
      max_data_age_days: 3,
      max_single_fund_weight_pct: 30,
      target_weighted_risk_range: [4, 5.5],
    },
  },
  profile_path:
    'C:\\Users\\burha\\Documents\\Codex\\Fund Expert\\profiles\\default.json',
  source: 'saved',
};

function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return Promise.resolve({
    ok,
    status,
    json: () => Promise.resolve(body),
  });
}

describe('App', () => {
  async function openPortfolioSettings(user) {
    await user.click(
      screen.getByRole('button', { name: 'Web Run Settings' }),
    );
    await screen.findByRole('dialog', { name: 'Web Run Settings' });
  }

  beforeEach(() => {
    globalThis.fetch = vi.fn((url, options = {}) => {
      if (url.startsWith('/api/founders')) {
        return jsonResponse({
          universe: 'tefas',
          founders: [
            { name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 2 },
          ],
        });
      }
      if (url === '/api/selection-rules') {
        return jsonResponse(
          options.method === 'PUT'
            ? JSON.parse(options.body)
            : selectionRulesBody,
        );
      }
      if (url === '/api/build-profile') {
        return jsonResponse(
          options.method === 'PUT'
            ? {
                ...buildProfileBody,
                profile: JSON.parse(options.body),
              }
            : buildProfileBody,
        );
      }
      return jsonResponse(responseBody);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('generates and renders the initial portfolio with provenance', async () => {
    render(<App />);

    expect(await screen.findByText('AAA')).toBeInTheDocument();
    const portfolioPanel = screen.getByText('Selected Portfolio').closest('.glass-panel');
    const allocationChart = await screen.findByText('Allocation chart');
    expect(portfolioPanel.nextElementSibling).toContainElement(allocationChart);
    expect(screen.getByText('2026-05-02 11:02')).toBeInTheDocument();
    expect(screen.getByText('Data Exported · legacy')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/generate',
      expect.objectContaining({ method: 'POST' }),
    );
    const firstGenerate = fetch.mock.calls.find(
      ([url]) => url === '/api/generate',
    );
    expect(JSON.parse(firstGenerate[1].body).refresh_data).toBe(true);
  });

  it('keeps the automatic first run out of the history but not a requested one', async () => {
    const user = userEvent.setup();
    render(
      <StrictMode>
        <App />
      </StrictMode>,
    );
    await screen.findByText('AAA');

    const generateBodies = () =>
      fetch.mock.calls
        .filter(([url]) => url === '/api/generate')
        .map(([, options]) => JSON.parse(options.body));
    // StrictMode mounts twice; the server still finishes the aborted request.
    expect(generateBodies().map((body) => body.save_history)).toEqual([false, false]);

    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    await waitFor(() => expect(generateBodies()).toHaveLength(3));
    expect(generateBodies()[2]).not.toHaveProperty('save_history');
  });

  it('submits portfolio size as a number', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    fireEvent.change(screen.getByLabelText('Portfolio Size (N)'), {
      target: { value: '12' },
    });
    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));

    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    const payload = JSON.parse(generateCalls()[1][1].body);
    expect(payload.n).toBe(12);
    expect(typeof payload.n).toBe('number');
  });

  it('names the size and fee priorities after what they score and submits them', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    await user.selectOptions(screen.getByLabelText('Fund size'), 'low');
    await user.selectOptions(screen.getByLabelText('Management fee'), 'high');
    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));

    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    const payload = JSON.parse(generateCalls()[1][1].body);
    expect(payload.volume_priority).toBe('low');
    expect(payload.fee_priority).toBe('high');
  });

  it('defaults to balanced diversification and submits it', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    expect(screen.getByLabelText('Diversification')).toHaveValue('balanced');
    const firstGenerate = fetch.mock.calls.find(
      ([url]) => url === '/api/generate',
    );
    expect(
      JSON.parse(firstGenerate[1].body).diversification_mode,
    ).toBe('balanced');
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
  });

  it('shows and submits the relaxed cap for a 12-fund portfolio', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    fireEvent.change(screen.getByLabelText('Portfolio Size (N)'), {
      target: { value: '12' },
    });
    await user.selectOptions(
      screen.getByLabelText('Diversification'),
      'relaxed',
    );

    expect(
      screen.getByText('Maximum 4 funds per strategy or named sector.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    expect(
      JSON.parse(generateCalls()[1][1].body).diversification_mode,
    ).toBe('relaxed');
  });

  it('sends LLM picking with the chosen provider and model', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    expect(screen.queryByLabelText('LLM provider')).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Picked by'), 'llm');
    await user.selectOptions(screen.getByLabelText('LLM provider'), 'ollama');
    expect(screen.getByText('OLLAMA_API_KEY')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Model'), 'qwen3:32b');

    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    expect(screen.getByText('LLM · Ollama Cloud')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    const body = JSON.parse(generateCalls()[1][1].body);
    expect(body.selection_mode).toBe('llm');
    expect(body.llm_provider).toBe('ollama');
    expect(body.llm_model).toBe('qwen3:32b');
  });

  it('sends a blank model as null so the provider default applies', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    await user.selectOptions(screen.getByLabelText('Picked by'), 'llm');
    await user.type(screen.getByLabelText('Model'), '  ');
    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    expect(JSON.parse(generateCalls()[1][1].body).llm_model).toBeNull();
  });

  it('offers universe-specific fund scopes and sends the applied scope', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');
    expect(screen.getByText('Open to TEFAS')).toBeInTheDocument();
    const generateCalls = () =>
      globalThis.fetch.mock.calls.filter(([url]) => url === '/api/generate');
    expect(JSON.parse(generateCalls()[0][1].body).fund_scope).toBe('open');

    await openPortfolioSettings(user);
    const scope = screen.getByLabelText('Eligible funds');
    expect(scope).toHaveValue('open');
    expect(
      screen.getByRole('option', { name: 'All TEFAS funds' }),
    ).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Universe'), 'befas');
    expect(screen.getByRole('option', { name: 'Open to BEFAS' })).toBeInTheDocument();
    await user.selectOptions(scope, 'all');
    await user.click(screen.getByRole('button', { name: /apply/i }));

    expect(await screen.findByText('All BEFAS funds')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    expect(JSON.parse(generateCalls()[1][1].body)).toMatchObject({
      universe: 'befas',
      fund_scope: 'all',
    });
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/founders?universe=befas&fund_scope=all&investor_type=retail',
      expect.anything(),
    );
  });

  it('reloads founders and resets the selection when the fund scope changes', async () => {
    globalThis.fetch = vi.fn((url) => {
      if (url === '/api/founders?universe=tefas&fund_scope=open&investor_type=retail') {
        return jsonResponse({
          universe: 'tefas',
          fund_scope: 'open',
          founders: [{ name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 2 }],
        });
      }
      if (url === '/api/founders?universe=tefas&fund_scope=all&investor_type=retail') {
        return jsonResponse({
          universe: 'tefas',
          fund_scope: 'all',
          founders: [{ name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 5 }],
        });
      }
      return jsonResponse(responseBody);
    });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    await user.selectOptions(
      screen.getByLabelText('Founder (Kurucu)'),
      'AK PORTFÖY YÖNETİMİ A.Ş.',
    );

    await user.selectOptions(screen.getByLabelText('Eligible funds'), 'all');

    expect(
      await screen.findByRole('option', {
        name: 'AK PORTFÖY YÖNETİMİ A.Ş. (5)',
      }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Founder (Kurucu)')).toHaveValue('');
  });

  it('shows how many Serbest funds a retail run excluded', async () => {
    globalThis.fetch = vi.fn((url) => {
      if (url === '/api/generate') {
        return jsonResponse({
          ...responseBody,
          header: {
            ...responseBody.header,
            investor_type: 'retail',
            excluded_qualified_only: 386,
          },
        });
      }
      return jsonResponse(responseBody);
    });
    render(<App />);

    expect(
      await screen.findByText(/386 Serbest funds excluded/),
    ).toBeInTheDocument();
  });

  it('marks a qualified run as Serbest-eligible', async () => {
    globalThis.fetch = vi.fn((url) => {
      if (url === '/api/generate') {
        return jsonResponse({
          ...responseBody,
          header: {
            ...responseBody.header,
            investor_type: 'qualified',
            excluded_qualified_only: 0,
          },
        });
      }
      return jsonResponse(responseBody);
    });
    render(<App />);

    expect(await screen.findByText('Serbest funds eligible')).toBeInTheDocument();
    expect(screen.queryByText(/Serbest funds? excluded/)).not.toBeInTheDocument();
  });

  it('sends the investor type and reloads founders for it', async () => {
    globalThis.fetch = vi.fn((url) => {
      if (url === '/api/founders?universe=tefas&fund_scope=open&investor_type=retail') {
        return jsonResponse({
          universe: 'tefas',
          fund_scope: 'open',
          investor_type: 'retail',
          founders: [{ name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 2 }],
        });
      }
      if (url === '/api/founders?universe=tefas&fund_scope=open&investor_type=qualified') {
        return jsonResponse({
          universe: 'tefas',
          fund_scope: 'open',
          investor_type: 'qualified',
          founders: [{ name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 9 }],
        });
      }
      return jsonResponse(responseBody);
    });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');
    const generateCalls = () =>
      globalThis.fetch.mock.calls.filter(([url]) => url === '/api/generate');
    expect(JSON.parse(generateCalls()[0][1].body).investor_type).toBe('retail');

    await openPortfolioSettings(user);
    await user.selectOptions(
      screen.getByLabelText('Founder (Kurucu)'),
      'AK PORTFÖY YÖNETİMİ A.Ş.',
    );
    await user.selectOptions(screen.getByLabelText('Investor type'), 'qualified');

    expect(
      await screen.findByRole('option', { name: 'AK PORTFÖY YÖNETİMİ A.Ş. (9)' }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Founder (Kurucu)')).toHaveValue('');

    await user.click(screen.getByRole('button', { name: /apply/i }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    expect(JSON.parse(generateCalls()[1][1].body).investor_type).toBe('qualified');
    expect(screen.getByText('Qualified investor')).toBeInTheDocument();
  });

  it('loads universe-specific founders and resets the selection on universe change', async () => {
    globalThis.fetch = vi.fn((url) => {
      if (url === '/api/founders?universe=tefas&fund_scope=open&investor_type=retail') {
        return jsonResponse({
          universe: 'tefas',
          founders: [
            { name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 2 },
          ],
        });
      }
      if (url === '/api/founders?universe=befas&fund_scope=open&investor_type=retail') {
        return jsonResponse({
          universe: 'befas',
          founders: [
            { name: 'AGESA HAYAT VE EMEKLİLİK A.Ş.', fund_count: 8 },
          ],
        });
      }
      return jsonResponse(responseBody);
    });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    await user.selectOptions(
      screen.getByLabelText('Founder (Kurucu)'),
      'AK PORTFÖY YÖNETİMİ A.Ş.',
    );
    expect(screen.getByLabelText('Founder (Kurucu)')).toHaveValue(
      'AK PORTFÖY YÖNETİMİ A.Ş.',
    );

    await user.selectOptions(screen.getByLabelText('Universe'), 'befas');

    await waitFor(() =>
      expect(
        screen.getByRole('option', {
          name: 'AGESA HAYAT VE EMEKLİLİK A.Ş. (8)',
        }),
      ).toBeInTheDocument(),
    );
    expect(screen.getByLabelText('Founder (Kurucu)')).toHaveValue('');
  });

  describe('founder list errors', () => {
    const scopeMessage =
      'The local TEFAS data cannot serve this fund scope. Refresh the data and try again.';
    const foundersBody = {
      founders: [{ name: 'AK PORTFÖY YÖNETİMİ A.Ş.', fund_count: 2 }],
    };
    const scopeError = () =>
      jsonResponse(
        { detail: { code: 'FUND_SCOPE_UNAVAILABLE', message: scopeMessage } },
        { ok: false, status: 503 },
      );

    function mockFounders(foundersFor) {
      let runs = 0;
      globalThis.fetch = vi.fn((url, options = {}) => {
        if (url.startsWith('/api/founders')) {
          const query = new URLSearchParams(url.split('?')[1]);
          return foundersFor(query, options);
        }
        runs += 1;
        return jsonResponse({
          ...responseBody,
          data_snapshot: { ...responseBody.data_snapshot, bundle_id: `bundle-${runs}` },
        });
      });
    }

    it('shows the API message for applied settings until a new snapshot loads founders', async () => {
      let available = false;
      mockFounders(() => (available ? jsonResponse(foundersBody) : scopeError()));
      const user = userEvent.setup();
      render(<App />);
      await screen.findByText('AAA');

      await openPortfolioSettings(user);
      expect(await screen.findByRole('alert')).toHaveTextContent(scopeMessage);
      await user.click(screen.getByRole('button', { name: 'Cancel' }));

      available = true;
      await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));
      await openPortfolioSettings(user);
      expect(
        await screen.findByRole('option', { name: 'AK PORTFÖY YÖNETİMİ A.Ş. (2)' }),
      ).toBeInTheDocument();
      expect(screen.queryByText(scopeMessage)).not.toBeInTheDocument();
    });

    it('shows the API message for unapplied settings until founders load', async () => {
      mockFounders((query) =>
        query.get('fund_scope') === 'all' && query.get('investor_type') === 'retail'
          ? scopeError()
          : jsonResponse(foundersBody),
      );
      const user = userEvent.setup();
      render(<App />);
      await screen.findByText('AAA');

      await openPortfolioSettings(user);
      const scope = screen.getByLabelText('Eligible funds');
      await user.selectOptions(scope, 'all');
      expect(await screen.findByText(scopeMessage)).toBeInTheDocument();

      // Still unapplied: the dialog loads these founders itself.
      await user.selectOptions(screen.getByLabelText('Investor type'), 'qualified');
      expect(
        await screen.findByRole('option', { name: 'AK PORTFÖY YÖNETİMİ A.Ş. (2)' }),
      ).toBeInTheDocument();
      expect(screen.queryByText(scopeMessage)).not.toBeInTheDocument();

      await user.selectOptions(screen.getByLabelText('Investor type'), 'retail');
      expect(await screen.findByText(scopeMessage)).toBeInTheDocument();
      // Back to the applied settings: the dialog uses the founders App loaded.
      await user.selectOptions(scope, 'open');
      expect(screen.queryByText(scopeMessage)).not.toBeInTheDocument();
    });

    it('shows other founder errors for applied and unapplied settings', async () => {
      mockFounders((query) =>
        query.get('fund_scope') === 'all'
          ? Promise.reject(new TypeError('Failed to fetch'))
          : jsonResponse(null, { ok: false, status: 500 }),
      );
      const user = userEvent.setup();
      render(<App />);
      await screen.findByText('AAA');

      await openPortfolioSettings(user);
      expect(
        await screen.findByText('Request failed with status 500.'),
      ).toBeInTheDocument();
      await user.selectOptions(screen.getByLabelText('Eligible funds'), 'all');
      expect(await screen.findByText('Failed to fetch')).toBeInTheDocument();
    });

    it('shows no error or loading note for requests aborted while their body is read', async () => {
      const aborted = [];
      let requests = 0;
      // App's first request hangs until the first snapshot replaces it.
      mockFounders((query, { signal }) =>
        ++requests === 1 || query.get('fund_scope') === 'all'
          ? Promise.resolve({
              ok: false,
              status: 503,
              json: () =>
                new Promise((resolve, reject) => {
                  signal.addEventListener('abort', () => {
                    aborted.push(query.get('fund_scope'));
                    reject(new DOMException('Aborted', 'AbortError'));
                  });
                }),
            })
          : jsonResponse(foundersBody),
      );
      const user = userEvent.setup();
      render(<App />);
      await screen.findByText('AAA');

      await openPortfolioSettings(user);
      const scope = screen.getByLabelText('Eligible funds');
      await user.selectOptions(scope, 'all');
      expect(screen.getByText('Loading founder options…')).toBeInTheDocument();
      await user.selectOptions(scope, 'open');

      expect(aborted).toEqual(['open', 'all']);
      expect(
        await screen.findByRole('option', { name: 'AK PORTFÖY YÖNETİMİ A.Ş. (2)' }),
      ).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.queryByText('Loading founder options…')).not.toBeInTheDocument();
    });
  });

  it('shows safe API error details', async () => {
    globalThis.fetch = vi.fn(() =>
      jsonResponse(
        {
          detail: {
            code: 'DATA_UNAVAILABLE',
            message: 'Data for TEFAS is unavailable or invalid.',
          },
        },
        { ok: false, status: 503 },
      ),
    );

    render(<App />);

    expect(
      await screen.findByText('Data for TEFAS is unavailable or invalid.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('disables submission while a request is pending', () => {
    globalThis.fetch = vi.fn(() => new Promise(() => {}));

    render(<App />);

    expect(
      screen.getByRole('button', { name: 'Refreshing & Generating…' }),
    ).toBeDisabled();
  });

  it('can explicitly generate with the existing data bundle', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await openPortfolioSettings(user);
    await user.click(
      screen.getByRole('checkbox', { name: /Refresh stale TEFAS data/ }),
    );
    await user.click(screen.getByRole('button', { name: 'Apply settings' }));
    await user.click(screen.getByRole('button', { name: 'Generate Portfolio' }));

    const generateCalls = () =>
      fetch.mock.calls.filter(([url]) => url === '/api/generate');
    await waitFor(() => expect(generateCalls()).toHaveLength(2));
    expect(JSON.parse(generateCalls()[1][1].body).refresh_data).toBe(false);
  });

  it('edits and saves the exact build-plugin profile without starting a build', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await user.click(
      screen.getByRole('button', { name: 'Build Plugin Profile' }),
    );
    expect(
      await screen.findByRole('dialog', { name: 'Build Plugin Profile' }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Target fund count')).toHaveValue(6);
    expect(screen.getByText(/profiles\\default.json/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Target fund count'), {
      target: { value: '8' },
    });
    await user.click(screen.getByRole('tab', { name: 'Scoring & selection' }));
    fireEvent.change(screen.getByLabelText('Management fee'), {
      target: { value: '0.2' },
    });
    await user.click(
      screen.getByRole('button', { name: 'Save plugin profile' }),
    );

    const putCalls = () =>
      fetch.mock.calls.filter(
        ([url, options]) =>
          url === '/api/build-profile' && options?.method === 'PUT',
      );
    await waitFor(() => expect(putCalls()).toHaveLength(1));
    const saved = JSON.parse(putCalls()[0][1].body);
    expect(saved.fund_count).toBe(8);
    expect(saved.metric_weights.management_fee).toBe(0.2);
    expect(saved.market_context.source_ids).toEqual(['garanti_bbva_yatirim']);
    expect(saved.schema_version).toBe('1.0');
    expect(
      await screen.findByText(
        'Saved. The next build-portfolio plugin run will use this profile.',
      ),
    ).toBeInTheDocument();
    expect(
      fetch.mock.calls.filter(([url]) => url === '/api/generate'),
    ).toHaveLength(1);
  });

  it('aborts the active request when unmounted', () => {
    globalThis.fetch = vi.fn(() => new Promise(() => {}));
    const { unmount } = render(<App />);
    const signal = fetch.mock.calls[0][1].signal;

    unmount();

    expect(signal.aborted).toBe(true);
  });

  it('edits selection rules and rebuilds with the existing data bundle', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');

    await user.click(
      screen.getByRole('button', { name: 'Edit Selection Rules' }),
    );
    expect(
      await screen.findByRole('dialog', { name: 'Selection Rules' }),
    ).toBeInTheDocument();

    const keyword = screen.getByLabelText('bucket_rules keyword 1');
    await user.clear(keyword);
    await user.type(keyword, 'HİSSE');
    await user.click(screen.getByRole('button', { name: 'Move rule 2 up' }));
    await user.click(screen.getByRole('button', { name: 'Save & Rebuild' }));

    const putCalls = () =>
      fetch.mock.calls.filter(
        ([url, options]) =>
          url === '/api/selection-rules' && options?.method === 'PUT',
      );
    await waitFor(() => expect(putCalls()).toHaveLength(1));
    const saved = JSON.parse(putCalls()[0][1].body);
    expect(saved.bucket_rules).toEqual([
      { keyword: 'DEĞİŞKEN', category: 'mixed' },
      { keyword: 'HİSSE', category: 'equity' },
    ]);

    await waitFor(() =>
      expect(
        fetch.mock.calls.filter(([url]) => url === '/api/generate'),
      ).toHaveLength(2),
    );
    const rebuild = fetch.mock.calls.filter(
      ([url]) => url === '/api/generate',
    )[1];
    expect(JSON.parse(rebuild[1].body).refresh_data).toBe(false);
    expect(JSON.parse(rebuild[1].body)).not.toHaveProperty('save_history');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('blocks duplicate rule keywords before saving', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText('AAA');
    await user.click(
      screen.getByRole('button', { name: 'Edit Selection Rules' }),
    );
    await screen.findByRole('dialog', { name: 'Selection Rules' });

    await user.click(screen.getByRole('button', { name: 'Add rule' }));
    await user.type(screen.getByLabelText('bucket_rules keyword 3'), 'değişken');
    await user.type(screen.getByLabelText('bucket_rules category 3'), 'mixed');
    await user.click(screen.getByRole('button', { name: 'Save & Rebuild' }));

    expect(
      screen.getByRole('alert'),
    ).toHaveTextContent('Keywords must be unique within each section.');
    expect(
      fetch.mock.calls.filter(
        ([url, options]) =>
          url === '/api/selection-rules' && options?.method === 'PUT',
      ),
    ).toHaveLength(0);
  });
});
