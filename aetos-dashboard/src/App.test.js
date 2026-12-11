import { render, screen } from '@testing-library/react';
import App from './App';

beforeEach(() => {
  global.fetch = jest.fn(() => Promise.reject(new Error('offline')));
});

afterEach(() => {
  delete global.fetch;
});

test('renders the search form and the read-only action', () => {
  render(<App />);
  expect(screen.getByText(/AETOS Technology Intelligence Platform/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Analyze Topic/i })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /View Stored/i })).toBeDisabled();
});

test('labels per-document fields as model output', () => {
  render(<App />);
  expect(screen.getByText(/extracted by the model and/i)).toBeInTheDocument();
});
