import { fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import { describeApiError } from './apiClient';

// Chart.js needs a real canvas; the charts themselves are not under test here.
jest.mock('react-chartjs-2', () => ({ Line: () => <div data-testid="chart" /> }));

const jsonResponse = (body, status = 200) =>
  Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });

const DOCS = [
  {
    doc_id: 'a1',
    title: 'Roadmap on Integrated Quantum Photonics',
    source_url: 'https://arxiv.org/abs/2102.00001',
    source: 'arxiv',
    published: { $date: '2021-02-05T00:00:00Z' },
    authors: ['A. Author', 'B. Author', 'C. Author', 'D. Author'],
    TRL: 4,
    TRL_justification: 'Benchtop experiments.',
    strategic_summary: 'Photonic chips are moving from benchtop to prototypes.',
    technologies: ['integrated photonics', 'LIDAR'],
    key_relationships: [{ subject: 'QPICs', relationship: 'enable', object: 'prototype chips' }],
    country: 'N/A',
    provider_company: 'N/A',
    funding_details: 'N/A',
    grounding_score: 1,
    guardrail_status: 'verified',
  },
];

const SYNTHESIS = {
  topic: 'photonics',
  document_count: 1,
  analytics: {
    method: 'deterministic',
    s_curve: [{ year: 2021, count: 1, cumulative_count: 1 }],
    trl_progression: { history: [{ year: 2021, avg_trl: 4 }], forecast: [] },
    convergence: [{ tech_1: 'integrated photonics', tech_2: 'LIDAR', strength: 1 }],
    notes: { s_curve: 'Count per year.', trl_progression: 'Yearly mean.', convergence: 'Pairs.' },
  },
  synthesis: {
    status: 'ok',
    model: 'test-model',
    overall_summary: 'Integrated photonics is maturing.',
    emerging_signals: [
      {
        signal: 'Chips replace benchtop setups.',
        sources: [{ ref: 1, title: 'Roadmap on Integrated Quantum Photonics', source_url: 'https://arxiv.org/abs/2102.00001' }],
      },
    ],
    key_players: [],
    unverified_signals: [],
    unverified_key_players: [],
    grounding_score: 1,
    guardrail_status: 'verified',
    cached: true,
    generated_at: '2026-12-01T10:00:00+00:00',
    usage: { calls: 1, total_tokens: 3210, llm_latency_s: 2.37 },
  },
};

afterEach(() => {
  delete global.fetch;
  window.history.replaceState(null, '', '/');
});

describe('offline', () => {
  beforeEach(() => {
    global.fetch = jest.fn(() => Promise.reject(new Error('offline')));
  });

  test('explains the project and offers example topics and links', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: /Technology intelligence from arXiv papers/i })).toBeInTheDocument();
    expect(screen.getByText(/computes publication curves/i)).toBeInTheDocument();
    const examples = screen.getByRole('group', { name: /Try a stored analysis/i });
    ['photonics', 'quantum computing', 'solid state batteries'].forEach((name) =>
      expect(within(examples).getByRole('button', { name })).toBeInTheDocument()
    );
    expect(screen.getByRole('link', { name: 'Source' })).toHaveAttribute(
      'href',
      'https://github.com/Caravaleer/Aetos'
    );
    expect(screen.getByRole('link', { name: 'Design doc' })).toHaveAttribute(
      'href',
      'https://github.com/Caravaleer/Aetos/blob/main/docs/ARCHITECTURE.md'
    );
    expect(screen.getByRole('button', { name: /View stored/i })).toBeDisabled();
    const themes = screen.getByRole('group', { name: 'Colour theme' });
    expect(within(themes).getAllByRole('button')).toHaveLength(3);
  });

  test('analyze without operator credentials explains that a key is needed', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: /Analyze topic/i }));
    expect(screen.getByText(/needs the operator API key/i, { selector: 'strong' })).toBeInTheDocument();
    expect(global.fetch).not.toHaveBeenCalledWith(
      expect.stringContaining('/api/analyze/'),
      expect.anything()
    );
  });
});

test('an example topic loads the synthesis, charts and papers with provenance labels', async () => {
  global.fetch = jest.fn((url) => {
    if (url.includes('/api/topics')) {
      return jsonResponse({ topics: [{ topic: 'photonics', document_count: 1 }] });
    }
    if (url.includes('/api/healthz')) return jsonResponse({ auth_required: true });
    if (url.includes('/api/documents/photonics')) return jsonResponse(DOCS);
    if (url.includes('/api/analytics/synthesis/photonics')) return jsonResponse(SYNTHESIS);
    return jsonResponse({ error: { code: 'not_found', message: 'nope' } }, 404);
  });
  render(<App />);

  fireEvent.click(await screen.findByRole('button', { name: /photonics\s*1 paper/i }));

  expect(await screen.findByText('Integrated photonics is maturing.')).toBeInTheDocument();
  expect(screen.getAllByText('Model-generated').length).toBeGreaterThan(0);
  expect(screen.getAllByText('Computed').length).toBeGreaterThan(0);
  expect(screen.getByRole('link', { name: /Source 1: Roadmap/i })).toHaveAttribute(
    'href',
    'https://arxiv.org/abs/2102.00001'
  );
  expect(screen.getAllByTestId('chart')).toHaveLength(2);
  const figures = screen.getByLabelText('Key figures');
  expect(figures).toHaveTextContent('Papers1');
  expect(figures).toHaveTextContent('Synthesis grounding100%');
  expect(figures).toHaveTextContent('Tokens3.2k');
  expect(figures).toHaveTextContent('Model latency2.4 s');
  const usageNote = screen.getByTestId('synthesis-usage');
  expect(usageNote).toHaveTextContent('(cached; regenerated when the stored papers change)');
  expect(usageNote).toHaveTextContent('1 model call · 3.2k tokens · 2.4 s');

  // Per-paper detail is collapsed until asked for.
  expect(screen.getByText('Model-extracted')).toBeInTheDocument();
  expect(screen.queryByText('Benchtop experiments.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Show details' }));
  expect(screen.getByText('Benchtop experiments.')).toBeInTheDocument();
  expect(screen.queryByText('Country')).not.toBeInTheDocument(); // N/A fields are hidden
});

test('describeApiError turns error envelopes into friendly messages', () => {
  const scope = describeApiError(
    { error: { type: 'authentication_error', code: 'insufficient_scope', message: 'x', request_id: 'req_1' } },
    403
  );
  expect(scope.title).toBe('Read-only demo');
  expect(scope.requestId).toBe('req_1');

  const topic = describeApiError(
    { error: { code: 'invalid_topic', message: 'Topic contains disallowed characters.' } },
    400
  );
  expect(topic.message).toBe('Topic contains disallowed characters.');

  expect(describeApiError(null, 504).title).toMatch(/timed out/i);
  expect(describeApiError(null, 0).title).toMatch(/Cannot reach/i);
});
