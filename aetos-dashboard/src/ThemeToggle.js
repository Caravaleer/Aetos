import React from 'react';
import { MonitorIcon, MoonIcon, SunIcon } from './Icons';

const OPTIONS = [
  { value: 'system', label: 'System', Icon: MonitorIcon },
  { value: 'light', label: 'Light', Icon: SunIcon },
  { value: 'dark', label: 'Dark', Icon: MoonIcon },
];

// Three-way theme switch: System (follow the OS), Light, Dark. Each option is a
// toggle button (aria-pressed) inside a labelled group, so it is reachable with
// Tab and operable with Enter/Space.
const ThemeToggle = ({ preference, onChange }) => (
  <div className="theme-toggle" role="group" aria-label="Colour theme">
    {OPTIONS.map(({ value, label, Icon }) => (
      <button
        key={value}
        type="button"
        className="theme-toggle-option"
        aria-pressed={preference === value}
        aria-label={`${label} theme`}
        title={`${label} theme`}
        onClick={() => onChange(value)}
      >
        <Icon />
      </button>
    ))}
  </div>
);

export default ThemeToggle;
