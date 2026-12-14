import fs from 'fs';
import path from 'path';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import ThemeToggle from './ThemeToggle';
import { THEME_STORAGE_KEY, applyTheme, resolveTheme, useTheme } from './theme';

// A controllable prefers-color-scheme media query.
function mockSystemTheme(initial) {
  const listeners = new Set();
  const query = {
    matches: initial === 'dark',
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_type, fn) => listeners.add(fn),
    removeEventListener: (_type, fn) => listeners.delete(fn),
  };
  window.matchMedia = jest.fn(() => query);
  return {
    set(theme) {
      query.matches = theme === 'dark';
      act(() => listeners.forEach((fn) => fn({ matches: query.matches })));
    },
  };
}

const Harness = () => {
  const { preference, theme, setPreference } = useTheme();
  return (
    <>
      <ThemeToggle preference={preference} onChange={setPreference} />
      <output data-testid="theme">{theme}</output>
    </>
  );
};

const root = () => document.documentElement;
const pressed = (name) =>
  within(screen.getByRole('group', { name: 'Colour theme' })).getByRole('button', { name, pressed: true });

beforeEach(() => {
  window.localStorage.clear();
  root().removeAttribute('data-theme');
  root().removeAttribute('style');
});

afterEach(() => {
  delete window.matchMedia;
});

test('with no saved choice the theme follows the OS', () => {
  const system = mockSystemTheme('dark');
  render(<Harness />);
  expect(root()).toHaveAttribute('data-theme', 'dark');
  expect(root().style.colorScheme).toBe('dark');
  expect(pressed('System theme')).toBeInTheDocument();

  system.set('light');
  expect(root()).toHaveAttribute('data-theme', 'light');
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
});

test('the toggle overrides the OS and the choice persists across reloads', () => {
  const system = mockSystemTheme('light');
  const { unmount } = render(<Harness />);
  expect(root()).toHaveAttribute('data-theme', 'light');

  fireEvent.click(screen.getByRole('button', { name: 'Dark theme' }));
  expect(root()).toHaveAttribute('data-theme', 'dark');
  expect(pressed('Dark theme')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Light theme' })).toHaveAttribute('aria-pressed', 'false');
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark');

  // An explicit choice ignores later OS changes.
  system.set('light');
  expect(root()).toHaveAttribute('data-theme', 'dark');

  // "Reload": a fresh mount reads the saved choice.
  unmount();
  root().removeAttribute('data-theme');
  render(<Harness />);
  expect(root()).toHaveAttribute('data-theme', 'dark');
  expect(pressed('Dark theme')).toBeInTheDocument();
});

test('choosing System clears the saved choice and follows the OS again', () => {
  mockSystemTheme('dark');
  window.localStorage.setItem(THEME_STORAGE_KEY, 'light');
  render(<Harness />);
  expect(root()).toHaveAttribute('data-theme', 'light');

  fireEvent.click(screen.getByRole('button', { name: 'System theme' }));
  expect(root()).toHaveAttribute('data-theme', 'dark');
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
});

test('an unknown saved value or a missing matchMedia falls back to light', () => {
  window.localStorage.setItem(THEME_STORAGE_KEY, 'sepia');
  expect(resolveTheme('system')).toBe('light');
  render(<Harness />);
  expect(screen.getByTestId('theme')).toHaveTextContent('light');
  expect(pressed('System theme')).toBeInTheDocument();
});

test('the theme-color meta tag takes its colour from the CSS token', () => {
  const meta = document.createElement('meta');
  meta.setAttribute('name', 'theme-color');
  meta.setAttribute('content', '#ffffff');
  document.head.appendChild(meta);
  root().style.setProperty('--color-browser-chrome', '#0d1117');
  applyTheme('dark');
  expect(meta).toHaveAttribute('content', '#0d1117');
  meta.remove();
});

test('the pre-render script in index.html matches the CSS tokens and storage key', () => {
  const read = (file) => fs.readFileSync(path.join(__dirname, file), 'utf8');
  const css = read('App.css');
  const html = read('../public/index.html');
  const token = (block) => block.match(/--color-browser-chrome:\s*([^;]+);/)[1].trim();
  const light = token(css.split(":root[data-theme='dark']")[0]);
  const dark = token(css.split(":root[data-theme='dark']")[1]);

  expect(html).toContain(`light: '${light}'`);
  expect(html).toContain(`dark: '${dark}'`);
  expect(html).toContain(`localStorage.getItem('${THEME_STORAGE_KEY}')`);
});
