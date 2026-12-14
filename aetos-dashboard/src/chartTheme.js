import { useEffect, useState } from 'react';

// Chart.js draws on a canvas, so it cannot use CSS variables directly. The chart
// colours are read from the design tokens in App.css at runtime and re-read when
// the theme changes (a class/attribute/style change on <html> or <body>, or the
// OS colour scheme), so a theme switch recolours the charts too.
const TOKENS = {
  series1: '--chart-1',
  series1Fill: '--chart-1-fill',
  series2: '--chart-2',
  grid: '--chart-grid',
  axis: '--chart-axis',
  tooltipBg: '--chart-tooltip-bg',
  tooltipFg: '--chart-tooltip-fg',
  tooltipMuted: '--chart-tooltip-muted',
  tooltipBorder: '--chart-tooltip-border',
  pointRing: '--chart-point-ring',
  font: '--font-sans',
};

export function readChartTheme() {
  const theme = {};
  const node = typeof document !== 'undefined' ? document.body || document.documentElement : null;
  const styles = node && typeof window.getComputedStyle === 'function' ? window.getComputedStyle(node) : null;
  Object.entries(TOKENS).forEach(([key, cssVar]) => {
    const value = styles ? styles.getPropertyValue(cssVar).trim() : '';
    // An unset token falls back to Chart.js's own default.
    theme[key] = value || undefined;
  });
  return theme;
}

const sameTheme = (a, b) => Object.keys(TOKENS).every((key) => a[key] === b[key]);

export function useChartTheme() {
  const [theme, setTheme] = useState(readChartTheme);

  useEffect(() => {
    const update = () =>
      setTheme((prev) => {
        const next = readChartTheme();
        return sameTheme(prev, next) ? prev : next;
      });

    const observers = [];
    if (typeof MutationObserver === 'function') {
      [document.documentElement, document.body].forEach((node) => {
        if (!node) return;
        const observer = new MutationObserver(update);
        observer.observe(node, { attributes: true, attributeFilter: ['class', 'style', 'data-theme'] });
        observers.push(observer);
      });
    }

    const media =
      typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-color-scheme: dark)') : null;
    if (media && typeof media.addEventListener === 'function') media.addEventListener('change', update);

    return () => {
      observers.forEach((observer) => observer.disconnect());
      if (media && typeof media.removeEventListener === 'function') media.removeEventListener('change', update);
    };
  }, []);

  return theme;
}
