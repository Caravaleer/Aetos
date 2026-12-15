import fs from 'fs';
import path from 'path';
import { fireEvent, render, screen, within } from '@testing-library/react';
import DocumentList, { isTrlApplicable, trlCountNote } from './DocumentList';
import { trlSubtitle } from './AnalyticsDashboard';

const base = {
  source: 'arxiv',
  strategic_summary: 'Summary.',
  technologies: [],
  key_relationships: [],
  grounding_score: 1,
  guardrail_status: 'verified',
};

const REVIEW = {
  ...base,
  doc_id: 'r1',
  title: 'Roadmap on Integrated Quantum Photonics',
  TRL: null,
  trl_applicable: false,
  trl_not_applicable_reason: 'literature review',
  TRL_justification: 'A roadmap covering many technologies; no single one to assess.',
};

// Stored before trl_applicable existed: integer TRL and no flag.
const LEGACY = {
  ...base,
  doc_id: 'p1',
  title: 'A packaged photonic source',
  TRL: 4,
  TRL_justification: 'Benchtop experiments.',
};

const card = (title) => screen.getByRole('heading', { name: title }).closest('article');

test('a paper without an applicable TRL shows "TRL n/a" and its reason instead of a meter', () => {
  render(<DocumentList documents={[REVIEW, LEGACY]} />);

  const review = card(REVIEW.title);
  expect(within(review).getByText('TRL n/a · literature review')).toBeInTheDocument();
  expect(review.querySelector('.badge-trl-na')).not.toBeNull();
  expect(review.querySelector('.trl-meter')).toBeNull();
  expect(within(review).queryByText('/9')).not.toBeInTheDocument();

  const legacy = card(LEGACY.title);
  expect(legacy.querySelector('.badge-trl-na')).toBeNull();
  expect(legacy.querySelector('.trl-meter')).not.toBeNull();
  expect(within(legacy).getByText('/9')).toBeInTheDocument();

  fireEvent.click(within(review).getByRole('button', { name: 'Show details' }));
  expect(within(review).getByText('Why no TRL')).toBeInTheDocument();
  expect(within(review).getByText(REVIEW.TRL_justification)).toBeInTheDocument();
  fireEvent.click(within(legacy).getByRole('button', { name: 'Show details' }));
  expect(within(legacy).getByText('Why this TRL')).toBeInTheDocument();

  expect(screen.getByTestId('trl-scored-count')).toHaveTextContent(
    '1 of 2 papers has a TRL; the other is a review, survey or similar paper where a TRL does not apply.'
  );
});

test('the TRL count note is omitted when every paper has a TRL', () => {
  render(<DocumentList documents={[LEGACY]} />);
  expect(screen.queryByTestId('trl-scored-count')).not.toBeInTheDocument();
});

test('a not-applicable paper without a reason still reads "TRL n/a"', () => {
  render(<DocumentList documents={[{ ...REVIEW, trl_not_applicable_reason: null }]} />);
  expect(screen.getByText('TRL n/a')).toBeInTheDocument();
});

test('isTrlApplicable treats only an explicit false as not applicable', () => {
  expect(isTrlApplicable(REVIEW)).toBe(false);
  expect(isTrlApplicable(LEGACY)).toBe(true);
  expect(isTrlApplicable({ ...LEGACY, trl_applicable: true })).toBe(true);
  expect(isTrlApplicable({ ...LEGACY, trl_applicable: null })).toBe(true);
});

test('count wording covers none, one and several papers without a TRL', () => {
  expect(trlCountNote(3, 3)).toMatch(/^None of these papers has a TRL/);
  expect(trlCountNote(5, 2)).toBe(
    '3 of 5 papers have a TRL; the other 2 are reviews, surveys or similar papers where a TRL does not apply.'
  );
});

test('the TRL chart subtitle says how many papers were scored', () => {
  const plain = 'Mean TRL per publication year, on the fixed 1–9 scale';
  expect(trlSubtitle(null, 0)).toBe(plain);
  expect(trlSubtitle(4, 0)).toBe(`${plain} · 4 of 4 papers scored`);
  expect(trlSubtitle(3, 2)).toBe(`${plain} · 3 of 5 papers scored; 2 without an applicable TRL`);
});

test('the n/a badge uses colour tokens defined in both the light and dark themes', () => {
  const css = fs.readFileSync(path.join(__dirname, 'App.css'), 'utf8');
  const rule = css.match(/\.badge-trl-na\s*\{([^}]*)\}/);
  expect(rule).not.toBeNull();
  const tokens = [...rule[1].matchAll(/var\((--[\w-]+)\)/g)].map((m) => m[1]);
  expect(tokens.length).toBeGreaterThanOrEqual(3);
  expect(rule[1]).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(/i); // no hard-coded colours

  const block = (selector) => {
    const start = css.indexOf(`${selector} {`);
    return css.slice(start, css.indexOf('\n}', start));
  };
  const light = block(':root');
  const dark = block(":root[data-theme='dark']");
  tokens.forEach((token) => {
    expect(light).toContain(`${token}:`);
    expect(dark).toContain(`${token}:`);
  });
});
