import { RotateCcw, Save, Settings2, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { getFounders } from '../api/fundexpert.js';
import {
  DEFAULT_CONFIG,
  DIVERSIFICATION_OPTIONS,
  HORIZON_OPTIONS,
  INVESTOR_TYPE_OPTIONS,
  LLM_PROVIDER_OPTIONS,
  PRIORITY_OPTIONS,
  RISK_LEVEL_OPTIONS,
  SELECTION_MODE_OPTIONS,
  UNIVERSE_OPTIONS,
  getDiversificationCap,
  getLlmProvider,
  getFundScopeLabel,
  getFundScopeOptions,
} from '../config.js';

function SelectField({ label, name, onChange, options, value }) {
  return (
    <div className="settings-field">
      <label htmlFor={`settings-${name}`}>{label}</label>
      <select
        id={`settings-${name}`}
        name={name}
        value={value ?? ''}
        onChange={onChange}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

function getOptionLabel(options, value) {
  return options.find((option) => option.value === value)?.label ?? value;
}

export default function PortfolioSettings({
  config,
  founders,
  foundersError,
  onApply,
  onClose,
}) {
  const [draftConfig, setDraftConfig] = useState(() => ({ ...config }));
  const [founderOptions, setFounderOptions] = useState(founders);
  const [founderLoading, setFounderLoading] = useState(false);
  const [founderError, setFounderError] = useState(foundersError);

  useEffect(() => {
    if (
      draftConfig.universe === config.universe &&
      draftConfig.fund_scope === config.fund_scope &&
      draftConfig.investor_type === config.investor_type
    ) {
      setFounderOptions(founders);
      setFounderLoading(false);
      setFounderError(foundersError);
      return undefined;
    }

    const controller = new AbortController();
    setFounderLoading(true);
    setFounderError(null);
    getFounders(draftConfig.universe, draftConfig.fund_scope, draftConfig.investor_type, {
      signal: controller.signal,
    })
      .then(setFounderOptions)
      .catch((requestError) => {
        // An abort while the body is read does not surface as an AbortError.
        if (!controller.signal.aborted) {
          setFounderOptions([]);
          setFounderError(requestError.message);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setFounderLoading(false);
        }
      });

    return () => controller.abort();
  }, [
    config.fund_scope,
    config.investor_type,
    config.universe,
    draftConfig.fund_scope,
    draftConfig.investor_type,
    draftConfig.universe,
    founders,
    foundersError,
  ]);

  const handleChange = (event) => {
    const { checked, name, type, value } = event.target;
    const nextValue =
      type === 'checkbox'
        ? checked
        : type === 'range'
          ? Number(value)
          : (name === 'founder' || name === 'llm_model') && value.trim() === ''
            ? null
            : value;

    setDraftConfig((previous) => {
      if (name === 'universe' || name === 'fund_scope' || name === 'investor_type') {
        return { ...previous, [name]: nextValue, founder: null };
      }
      return { ...previous, [name]: nextValue };
    });
  };

  const handleReset = () => {
    setDraftConfig({ ...DEFAULT_CONFIG });
  };

  const handleApply = () => {
    onApply({ ...draftConfig });
  };

  const cap = getDiversificationCap(
    draftConfig.n,
    draftConfig.diversification_mode,
  );
  const llmProvider = getLlmProvider(draftConfig.llm_provider);

  return (
    <div className="settings-modal-backdrop" role="presentation">
      <section
        className="glass-panel settings-editor"
        role="dialog"
        aria-modal="true"
        aria-labelledby="portfolio-settings-title"
      >
        <header className="settings-editor-header">
          <div>
            <p className="settings-eyebrow">
              <Settings2 size={16} /> Portfolio profile
            </p>
            <h2 id="portfolio-settings-title">Web Run Settings</h2>
            <p>
              Configure this dashboard's next generation. These fields mirror{' '}
              <code>DEFAULT_CONFIG</code> in <code>config.js</code> and do not alter
              the build plugin profile.
            </p>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="Close web run settings"
            onClick={onClose}
          >
            <X size={20} />
          </button>
        </header>

        <div className="settings-summary" aria-label="Draft settings summary">
          <div>
            <span>Target funds</span>
            <strong>{draftConfig.n}</strong>
          </div>
          <div>
            <span>Universe</span>
            <strong>
              {getFundScopeLabel(draftConfig.universe, draftConfig.fund_scope)}
            </strong>
          </div>
          <div>
            <span>Risk / horizon</span>
            <strong>
              {getOptionLabel(PRIORITY_OPTIONS, draftConfig.risk_level)} /{' '}
              {getOptionLabel(HORIZON_OPTIONS, draftConfig.horizon)}
            </strong>
          </div>
          <div>
            <span>Diversification cap</span>
            <strong>{cap} per group</strong>
          </div>
        </div>

        <div className="settings-editor-body">
          <section className="settings-section" aria-labelledby="settings-scope-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-scope-title">Scope</h3>
                <p>
                  Choose the fund universe, which of its funds are eligible, who is
                  investing, and an optional portfolio manager. Serbest funds are sold
                  only to qualified investors.
                </p>
              </div>
            </div>
            <div className="settings-grid settings-grid-three">
              <SelectField
                label="Universe"
                name="universe"
                value={draftConfig.universe}
                onChange={handleChange}
                options={UNIVERSE_OPTIONS}
              />
              <SelectField
                label="Eligible funds"
                name="fund_scope"
                value={draftConfig.fund_scope}
                onChange={handleChange}
                options={getFundScopeOptions(draftConfig.universe)}
              />
              <SelectField
                label="Investor type"
                name="investor_type"
                value={draftConfig.investor_type}
                onChange={handleChange}
                options={INVESTOR_TYPE_OPTIONS}
              />
              <SelectField
                label="Founder (Kurucu)"
                name="founder"
                value={draftConfig.founder}
                onChange={handleChange}
                options={[
                  { value: '', label: 'All founders' },
                  ...founderOptions.map((founder) => ({
                    value: founder.name,
                    label: `${founder.name} (${founder.fund_count})`,
                  })),
                ]}
              />
            </div>
            {founderLoading && (
              <p className="settings-inline-note" role="status">
                Loading founder options…
              </p>
            )}
            {founderError && (
              <p className="settings-inline-error" role="alert">
                {founderError}
              </p>
            )}
          </section>

          <section className="settings-section" aria-labelledby="settings-profile-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-profile-title">Risk profile</h3>
                <p>Set the time horizon and the highest fund risk rating (1–7) a run may pick.</p>
              </div>
            </div>
            <div className="settings-grid settings-grid-two">
              <SelectField
                label="Risk level"
                name="risk_level"
                value={draftConfig.risk_level}
                onChange={handleChange}
                options={RISK_LEVEL_OPTIONS}
              />
              <SelectField
                label="Horizon"
                name="horizon"
                value={draftConfig.horizon}
                onChange={handleChange}
                options={HORIZON_OPTIONS}
              />
            </div>
          </section>

          <section className="settings-section" aria-labelledby="settings-priorities-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-priorities-title">Scoring priorities</h3>
                <p>Choose the relative emphasis for fund size, management fee, and momentum.</p>
              </div>
            </div>
            <div className="settings-grid settings-grid-three">
              <SelectField
                label="Fund size"
                name="volume_priority"
                value={draftConfig.volume_priority}
                onChange={handleChange}
                options={PRIORITY_OPTIONS}
              />
              <SelectField
                label="Management fee"
                name="fee_priority"
                value={draftConfig.fee_priority}
                onChange={handleChange}
                options={PRIORITY_OPTIONS}
              />
              <SelectField
                label="Momentum"
                name="momentum_priority"
                value={draftConfig.momentum_priority}
                onChange={handleChange}
                options={PRIORITY_OPTIONS}
              />
            </div>
          </section>

          <section className="settings-section" aria-labelledby="settings-selection-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-selection-title">Portfolio shape</h3>
                <p>Define the target number of funds and the diversification guardrail.</p>
              </div>
            </div>
            <div className="settings-grid settings-grid-two">
              <div className="settings-field settings-range-field">
                <div className="settings-range-label">
                  <label htmlFor="settings-n">Portfolio Size (N)</label>
                  <output htmlFor="settings-n">{draftConfig.n} funds</output>
                </div>
                <input
                  id="settings-n"
                  type="range"
                  name="n"
                  min="3"
                  max="20"
                  value={draftConfig.n}
                  onChange={handleChange}
                />
                <div className="settings-range-scale" aria-hidden="true">
                  <span>3</span>
                  <span>20</span>
                </div>
              </div>
              <div>
                <SelectField
                  label="Diversification"
                  name="diversification_mode"
                  value={draftConfig.diversification_mode}
                  onChange={handleChange}
                  options={DIVERSIFICATION_OPTIONS}
                />
                <p className="settings-inline-note">
                  Maximum {cap} funds per strategy or named sector.
                </p>
              </div>
            </div>
          </section>

          <section className="settings-section" aria-labelledby="settings-picking-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-picking-title">Fund picking</h3>
                <p>
                  Quant score picks the top funds by score. LLM picks lets a model choose
                  and weight funds from the quant shortlist, within the same caps.
                </p>
              </div>
            </div>
            <div className="settings-grid settings-grid-three">
              <SelectField
                label="Picked by"
                name="selection_mode"
                value={draftConfig.selection_mode}
                onChange={handleChange}
                options={SELECTION_MODE_OPTIONS}
              />
              {draftConfig.selection_mode === 'llm' && (
                <>
                  <SelectField
                    label="LLM provider"
                    name="llm_provider"
                    value={draftConfig.llm_provider}
                    onChange={handleChange}
                    options={LLM_PROVIDER_OPTIONS}
                  />
                  <div className="settings-field">
                    <label htmlFor="settings-llm_model">Model</label>
                    <input
                      id="settings-llm_model"
                      type="text"
                      name="llm_model"
                      maxLength={120}
                      placeholder={llmProvider.defaultModel}
                      value={draftConfig.llm_model ?? ''}
                      onChange={handleChange}
                    />
                  </div>
                </>
              )}
            </div>
            {draftConfig.selection_mode === 'llm' && (
              <p className="settings-inline-note">
                The API server reads the key from <code>{llmProvider.keyEnv}</code>. Leave
                the model blank to use {llmProvider.defaultModel}.
              </p>
            )}
          </section>

          <section className="settings-section" aria-labelledby="settings-passes-title">
            <div className="settings-section-heading">
              <div>
                <h3 id="settings-passes-title">Optional passes</h3>
                <p>Choose whether generation should run the news and data-refresh passes.</p>
              </div>
            </div>
            <div className="settings-check-grid">
              <label className="settings-checkbox" htmlFor="settings-news_enabled">
                <input
                  type="checkbox"
                  id="settings-news_enabled"
                  name="news_enabled"
                  checked={draftConfig.news_enabled}
                  onChange={handleChange}
                />
                <span>
                  <strong>Enable News Pass</strong>
                  <small>Penalize selected funds with recent negative-news hits.</small>
                </span>
              </label>
              <label className="settings-checkbox" htmlFor="settings-refresh_data">
                <input
                  type="checkbox"
                  id="settings-refresh_data"
                  name="refresh_data"
                  checked={draftConfig.refresh_data}
                  onChange={handleChange}
                />
                <span>
                  <strong>Refresh stale TEFAS data</strong>
                  <small>Refresh before generating when the local snapshot is stale.</small>
                </span>
              </label>
            </div>
          </section>
        </div>

        <footer className="settings-editor-footer">
          <span>Changes apply to the next run; source defaults remain in config.js.</span>
          <div>
            <button type="button" className="btn-secondary compact" onClick={handleReset}>
              <RotateCcw size={16} /> Reset defaults
            </button>
            <button type="button" className="btn-secondary compact" onClick={onClose}>
              Cancel
            </button>
            <button type="button" className="btn-primary compact" onClick={handleApply}>
              <Save size={16} /> Apply settings
            </button>
          </div>
        </footer>
      </section>
    </div>
  );
}
