import { useCallback, useEffect, useState } from 'react';

// Colour theme. The user's choice ("system", "light" or "dark") is kept in
// localStorage; "system" (the default) follows prefers-color-scheme. The
// resolved theme is written to <html data-theme>, which switches the design
// tokens in App.css. public/index.html runs the same resolution inline before
// React loads so the first paint already has the right theme.

export const THEME_STORAGE_KEY = 'aetos-theme';
export const THEME_PREFERENCES = ['system', 'light', 'dark'];
const DARK_QUERY = '(prefers-color-scheme: dark)';

function darkQuery() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(DARK_QUERY)
    : null;
}

export function systemTheme() {
  const query = darkQuery();
  return query && query.matches ? 'dark' : 'light';
}

export function readStoredPreference() {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    return value === 'light' || value === 'dark' ? value : 'system';
  } catch {
    return 'system';
  }
}

export function storePreference(preference) {
  try {
    if (preference === 'light' || preference === 'dark') {
      window.localStorage.setItem(THEME_STORAGE_KEY, preference);
    } else {
      window.localStorage.removeItem(THEME_STORAGE_KEY);
    }
  } catch {
    // Storage can be unavailable (private mode, blocked); the choice then lasts
    // for this page view only.
  }
}

export function resolveTheme(preference) {
  return preference === 'light' || preference === 'dark' ? preference : systemTheme();
}

export function applyTheme(theme) {
  const root = document.documentElement;
  if (root.getAttribute('data-theme') !== theme) root.setAttribute('data-theme', theme);
  root.style.colorScheme = theme;

  // Match the mobile browser UI to the page. The colour lives in the CSS
  // tokens; getComputedStyle reflects the data-theme set just above.
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta && typeof window.getComputedStyle === 'function') {
    const chrome = window.getComputedStyle(root).getPropertyValue('--color-browser-chrome').trim();
    if (chrome) meta.setAttribute('content', chrome);
  }
}

export function useTheme() {
  const [preference, setPreferenceState] = useState(readStoredPreference);
  const [system, setSystem] = useState(systemTheme);
  const theme = preference === 'system' ? system : preference;

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  // Follow OS changes (only visible while the preference is "system").
  useEffect(() => {
    const query = darkQuery();
    if (!query) return undefined;
    const update = () => setSystem(query.matches ? 'dark' : 'light');
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', update);
      return () => query.removeEventListener('change', update);
    }
    if (typeof query.addListener === 'function') {
      query.addListener(update);
      return () => query.removeListener(update);
    }
    return undefined;
  }, []);

  // Keep other open tabs in step.
  useEffect(() => {
    const onStorage = (event) => {
      if (event.key === THEME_STORAGE_KEY || event.key === null) setPreferenceState(readStoredPreference());
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const setPreference = useCallback((next) => {
    const value = THEME_PREFERENCES.includes(next) ? next : 'system';
    storePreference(value);
    setPreferenceState(value);
  }, []);

  return { preference, theme, setPreference };
}
