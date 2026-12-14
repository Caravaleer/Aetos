// Formats model usage reported by the API, e.g. "10 model calls · 12.4k tokens · 8.1 s".
// Token counts come from the model API's usage metadata; no cost is estimated here.

export const compactNumber = (value) => {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(value);
};

export function formatUsage(usage) {
  if (!usage || typeof usage !== 'object' || !(usage.calls > 0)) return '';
  const calls = `${usage.calls} model call${usage.calls === 1 ? '' : 's'}`;
  const tokens = `${compactNumber(Number(usage.total_tokens) || 0)} tokens`;
  const latency = `${(Number(usage.llm_latency_s) || 0).toFixed(1)} s`;
  return [calls, tokens, latency].join(' · ');
}

export function formatGeneratedAt(isoString) {
  if (!isoString) return '';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}
