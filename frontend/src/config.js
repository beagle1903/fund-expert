export const DIVERSIFICATION_OPTIONS = [
  { value: 'strict', label: 'Strict' },
  { value: 'balanced', label: 'Balanced' },
  { value: 'relaxed', label: 'Relaxed' },
];

export const UNIVERSE_OPTIONS = [
  { value: 'tefas', label: 'TEFAS' },
  { value: 'befas', label: 'BEFAS' },
];

export function getFundScopeOptions(universe) {
  const platform = universe.toUpperCase();
  return [
    { value: 'open', label: `Open to ${platform}` },
    { value: 'all', label: `All ${platform} funds` },
  ];
}

export function getFundScopeLabel(universe, fundScope) {
  return getFundScopeOptions(universe).find((option) => option.value === fundScope)
    ?.label;
}

// Serbest funds are sold only to qualified investors, so retail runs drop them.
export const INVESTOR_TYPE_OPTIONS = [
  { value: 'retail', label: 'Retail (no Serbest funds)' },
  { value: 'qualified', label: 'Qualified investor' },
];

// `periods` names the return columns each horizon averages; keep it in step
// with `horizon_buckets` in fundexpert/config.py.
export const HORIZON_OPTIONS = [
  { value: 'short', label: 'Short', periods: '1M & 3M' },
  { value: 'medium', label: 'Medium', periods: '6M & 1Y' },
  { value: 'long', label: 'Long', periods: '3Y & 5Y' },
];

export const SELECTION_MODE_OPTIONS = [
  { value: 'quant', label: 'Quant score' },
  { value: 'llm', label: 'LLM picks' },
];

export const LLM_PROVIDER_OPTIONS = [
  { value: 'openrouter', label: 'OpenRouter', keyEnv: 'OPENROUTER_API_KEY', defaultModel: 'nvidia/nemotron-3.5-super-vl:free' },
  { value: 'ollama', label: 'Ollama Cloud', keyEnv: 'OLLAMA_API_KEY', defaultModel: 'gpt-oss:120b' },
];

export function getLlmProvider(value) {
  return LLM_PROVIDER_OPTIONS.find((option) => option.value === value) ?? LLM_PROVIDER_OPTIONS[0];
}

export const PRIORITY_OPTIONS = [
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
];

// Highest fund risk rating (SRRI, 1-7) each level can pick; keep it in step
// with `risk_level_max_srri` in fundexpert/config.py.
export const RISK_LEVEL_OPTIONS = [
  { value: 'low', label: 'Low (rated 3 or lower)' },
  { value: 'medium', label: 'Medium (rated 5 or lower)' },
  { value: 'high', label: 'High (no limit)' },
];

const DIVERSIFICATION_CAPS = {
  strict: [2, 2, 2],
  balanced: [2, 3, 4],
  relaxed: [3, 4, 5],
};

export function getDiversificationCap(n, mode) {
  const band = n <= 11 ? 0 : n <= 15 ? 1 : 2;
  return DIVERSIFICATION_CAPS[mode][band];
}

export const DEFAULT_CONFIG = {
  universe: 'tefas',
  fund_scope: 'open',
  investor_type: 'retail',
  founder: null,
  risk_level: 'medium',
  horizon: 'medium',
  volume_priority: 'medium',
  fee_priority: 'medium',
  momentum_priority: 'medium',
  n: 8,
  diversification_mode: 'balanced',
  news_enabled: false,
  refresh_data: true,
  selection_mode: 'quant',
  llm_provider: 'openrouter',
  llm_model: null,
};
