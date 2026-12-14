import { formatGeneratedAt, formatUsage } from './usage';

test('formatUsage summarises calls, tokens and latency', () => {
  expect(formatUsage({ calls: 10, total_tokens: 12400, llm_latency_s: 8.08 })).toBe(
    '10 model calls · 12.4k tokens · 8.1 s'
  );
  expect(formatUsage({ calls: 1, total_tokens: 950, llm_latency_s: 1 })).toBe('1 model call · 950 tokens · 1.0 s');
});

test('formatUsage is empty when nothing was called or usage is missing', () => {
  expect(formatUsage(undefined)).toBe('');
  expect(formatUsage({ calls: 0, total_tokens: 0 })).toBe('');
});

test('formatGeneratedAt ignores missing or invalid timestamps', () => {
  expect(formatGeneratedAt(null)).toBe('');
  expect(formatGeneratedAt('not a date')).toBe('');
  expect(formatGeneratedAt('2026-12-01T10:00:00+00:00')).not.toBe('');
});
