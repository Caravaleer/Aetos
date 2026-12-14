import { readChartTheme } from './chartTheme';

afterEach(() => {
  document.body.removeAttribute('style');
});

test('chart colours come from the CSS design tokens at runtime', () => {
  document.body.style.setProperty('--chart-1', 'rgb(1, 2, 3)');
  document.body.style.setProperty('--chart-grid', 'rgb(4, 5, 6)');
  const theme = readChartTheme();
  expect(theme.series1).toBe('rgb(1, 2, 3)');
  expect(theme.grid).toBe('rgb(4, 5, 6)');

  // A theme switch that redefines a token is picked up on the next read.
  document.body.style.setProperty('--chart-1', 'rgb(7, 8, 9)');
  expect(readChartTheme().series1).toBe('rgb(7, 8, 9)');
});

test('an unset token falls back to the Chart.js default', () => {
  expect(readChartTheme().series2).toBeUndefined();
});
