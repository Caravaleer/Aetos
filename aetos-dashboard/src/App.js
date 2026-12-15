import React, { useState, useCallback, useEffect, useRef } from 'react';
import './App.css';
import AnalyticsDashboard from './AnalyticsDashboard';
import DocumentList from './DocumentList';
import {
  AlertIcon,
  BrandMark,
  ChartIcon,
  CheckCircleIcon,
  ExternalIcon,
  InfoIcon,
  LockIcon,
  SearchIcon,
} from './Icons';
import { SourceBadge } from './AnalyticsDashboard';
import { formatUsage } from './usage';
import ThemeToggle from './ThemeToggle';
import { useTheme } from './theme';
import {
  apiFetch,
  clearStoredToken,
  describeApiError,
  exchangeApiKeyForToken,
  getStoredToken,
  hasDemoToken,
} from './apiClient';

const REPO_URL = 'https://github.com/Caravaleer/Aetos';
const DESIGN_DOC_URL = 'https://github.com/Caravaleer/Aetos/blob/main/docs/ARCHITECTURE.md';

// Shown when GET /api/topics is unavailable or has nothing recorded yet.
const FALLBACK_TOPICS = ['photonics', 'quantum computing', 'solid state batteries'];

const POLL_INTERVAL_MS = 2000;
// Hosted builds set REACT_APP_MAX_DOCUMENTS to match the API's AETOS_MAX_DOCUMENTS
// (jobs run inline there, so each analysis must finish within the function limit).
const MAX_DOCUMENTS = Number(process.env.REACT_APP_MAX_DOCUMENTS) || 50;
const DOC_COUNT_OPTIONS = [5, 10, 20, 50].filter((n) => n <= MAX_DOCUMENTS);
const DEFAULT_DOCUMENTS = Math.min(20, MAX_DOCUMENTS);
const MAX_POLL_ATTEMPTS = 90;
const AUTH_FAILURE_CODES = new Set(['token_expired', 'invalid_token']);

async function readJson(response) {
  return response.json().catch(() => null);
}

function readTopicFromUrl() {
  try {
    return new URLSearchParams(window.location.search).get('topic') || '';
  } catch {
    return '';
  }
}

function writeTopicToUrl(topic) {
  try {
    const url = new URL(window.location.href);
    if (topic) url.searchParams.set('topic', topic);
    else url.searchParams.delete('topic');
    window.history.replaceState(null, '', url.toString());
  } catch {
    // URL state is a convenience only.
  }
}

const Notice = ({ notice, onSignIn }) => {
  const ref = useRef(null);
  useEffect(() => {
    if (notice && ref.current && typeof ref.current.scrollIntoView === 'function') {
      ref.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }, [notice]);
  if (!notice) return null;
  let Icon = InfoIcon;
  if (notice.kind === 'error') Icon = AlertIcon;
  else if (notice.kind === 'success') Icon = CheckCircleIcon;
  return (
    <div
      ref={ref}
      className={`notice notice-${notice.kind} fade-in`}
      role={notice.kind === 'error' ? 'alert' : 'status'}
    >
      <Icon className="notice-icon" />
      <div className="notice-body">
        {notice.title && <strong className="notice-title">{notice.title}</strong>}
        <span>{notice.message}</span>
        {notice.requestId && <span className="notice-meta">Request ID: {notice.requestId}</span>}
      </div>
      {notice.offerSignIn && (
        <button type="button" className="btn btn-secondary btn-small" onClick={onSignIn}>
          Operator sign-in
        </button>
      )}
    </div>
  );
};

const ProgressPanel = ({ busy, elapsed }) => {
  const ref = useRef(null);
  const busyKind = busy?.kind;
  useEffect(() => {
    if (busyKind === 'analyze' && ref.current && typeof ref.current.scrollIntoView === 'function') {
      ref.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }, [busyKind]);
  if (!busy) return null;
  const isAnalyze = busy.kind === 'analyze';
  const progress = busy.progress;
  if (!isAnalyze) {
    return (
      <div className="analytics" aria-busy="true">
        <p className="loading-line" role="status" aria-live="polite">
          <span className="spinner spinner-small" aria-hidden="true" />
          <span>
            <strong>Loading stored analysis for “{busy.topic}”</strong> · Fetching stored papers…
          </span>
        </p>
        <div className="skeleton skeleton-title" aria-hidden="true" />
        <div className="stats" aria-hidden="true">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="skeleton skeleton-stat" />
          ))}
        </div>
        <div className="card skeleton-card" aria-hidden="true">
          <div className="skeleton skeleton-title" />
          <div className="skeleton skeleton-line w-90" />
          <div className="skeleton skeleton-line" />
          <div className="skeleton skeleton-line w-75" />
        </div>
      </div>
    );
  }
  const pct =
    progress && progress.total > 0 ? Math.min(100, Math.round((progress.current / progress.total) * 100)) : null;
  return (
    <div ref={ref} className="progress-panel fade-in" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <div className="progress-text">
        <strong>Analyzing “{busy.topic}”</strong>
        <span>
          Fetching up to {busy.numDocuments} arXiv papers and extracting fields with the model.
          This usually takes 20–30 seconds; the controls unlock when it finishes.
          {progress ? ` Paper ${progress.current} of ${progress.total}.` : ''}
        </span>
        <div className="progress-track" aria-hidden="true">
          <div
            className={`progress-bar ${pct !== null ? 'progress-bar-determinate' : ''}`}
            style={pct !== null ? { width: `${pct}%` } : undefined}
          />
        </div>
        <span className="progress-elapsed">{elapsed}s elapsed</span>
      </div>
    </div>
  );
};

function App() {
  const { preference: themePreference, setPreference: setThemePreference } = useTheme();
  const [topic, setTopic] = useState(readTopicFromUrl);
  const [numDocuments, setNumDocuments] = useState(DEFAULT_DOCUMENTS);
  const [busy, setBusy] = useState(null);
  const [elapsed, setElapsed] = useState(0);
  const [notice, setNotice] = useState(null);
  const [result, setResult] = useState(null);
  const [exampleTopics, setExampleTopics] = useState(() =>
    FALLBACK_TOPICS.map((name) => ({ topic: name }))
  );

  const [apiKeyInput, setApiKeyInput] = useState('');
  const [isAuthenticated, setIsAuthenticated] = useState(() => Boolean(getStoredToken()));
  const [authRequired, setAuthRequired] = useState(true);
  const [showSignIn, setShowSignIn] = useState(false);
  const [signInError, setSignInError] = useState('');
  const [signingIn, setSigningIn] = useState(false);

  const isMountedRef = useRef(true);
  const apiKeyRef = useRef(null);
  const initialTopicRef = useRef(topic);
  const resultsRef = useRef(null);

  const isBusy = Boolean(busy);
  const busyKind = busy?.kind;
  const busyTopic = busy?.topic;
  const isDemo = !isAuthenticated && hasDemoToken() && authRequired;
  const canAnalyze = isAuthenticated || !authRequired;

  const loadTopics = useCallback(async () => {
    try {
      const res = await apiFetch('/api/topics');
      if (!res.ok) return;
      const data = await readJson(res);
      const topics = Array.isArray(data?.topics) ? data.topics.filter((t) => t && t.topic) : [];
      if (topics.length > 0 && isMountedRef.current) setExampleTopics(topics);
    } catch {
      // Keep the fallback list.
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    const checkHealth = async () => {
      try {
        const res = await apiFetch('/api/healthz');
        if (res.ok) {
          const data = await readJson(res);
          if (isMountedRef.current && data) setAuthRequired(Boolean(data.auth_required));
        }
      } catch {
        // API may not be reachable during standalone render/tests.
      }
    };
    checkHealth();
    loadTopics();
    return () => {
      isMountedRef.current = false;
    };
  }, [loadTopics]);

  useEffect(() => {
    if (busyKind !== 'analyze') return undefined;
    setElapsed(0);
    const started = Date.now();
    const timer = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [busyKind, busyTopic]);

  useEffect(() => {
    if (showSignIn && apiKeyRef.current) apiKeyRef.current.focus();
  }, [showSignIn]);

  // On small screens the results start below the fold; bring them into view.
  useEffect(() => {
    const node = resultsRef.current;
    if (!result || !node || typeof node.scrollIntoView !== 'function') return;
    if (node.getBoundingClientRect().top > window.innerHeight * 0.75) {
      node.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }
  }, [result]);

  // A rejected operator token drops back to the demo token (if any).
  const handleAuthFailure = useCallback((described) => {
    if (AUTH_FAILURE_CODES.has(described.code)) {
      clearStoredToken();
      setIsAuthenticated(false);
      return true;
    }
    return false;
  }, []);

  const handleSignIn = async (event) => {
    event.preventDefault();
    const key = apiKeyInput.trim();
    if (!key) {
      setSignInError('Paste the operator API key first.');
      return;
    }
    setSigningIn(true);
    setSignInError('');
    try {
      await exchangeApiKeyForToken(key);
      setIsAuthenticated(true);
      setApiKeyInput('');
      setShowSignIn(false);
      setNotice({
        kind: 'success',
        title: 'Signed in as operator',
        message: 'You can now run new analyses. The token lasts for this browser tab only.',
      });
    } catch (error) {
      setSignInError(
        error.described
          ? `${error.described.title}. ${error.described.message}`
          : 'Could not reach the API to sign in.'
      );
    } finally {
      if (isMountedRef.current) setSigningIn(false);
    }
  };

  const handleSignOut = () => {
    clearStoredToken();
    setIsAuthenticated(false);
    setNotice({ kind: 'info', title: 'Signed out', message: 'Back to read-only mode.' });
  };

  const showDocuments = useCallback(
    async (currentTopic) => {
      let response;
      let data;
      try {
        response = await apiFetch(`/api/documents/${encodeURIComponent(currentTopic)}`);
        data = await readJson(response);
      } catch {
        response = null;
      }
      if (!isMountedRef.current) return false;
      if (!response || !response.ok) {
        const described = describeApiError(data, response?.status || 0, 'Could not load stored papers.');
        const signedOut = handleAuthFailure(described);
        setNotice({ kind: 'error', ...described, offerSignIn: signedOut });
        setResult(null);
        return false;
      }
      const documents = Array.isArray(data) ? data : [];
      setResult({ topic: currentTopic, documents });
      writeTopicToUrl(currentTopic);
      return documents.length > 0;
    },
    [handleAuthFailure]
  );

  const loadStored = useCallback(
    async (rawTopic) => {
      const currentTopic = (rawTopic || '').trim();
      if (!currentTopic) return;
      setTopic(currentTopic);
      setNotice(null);
      setBusy({ kind: 'load', topic: currentTopic });
      try {
        await showDocuments(currentTopic);
      } finally {
        if (isMountedRef.current) setBusy(null);
      }
    },
    [showDocuments]
  );

  // Load a topic passed in the URL (?topic=...) once on first render.
  useEffect(() => {
    if (initialTopicRef.current) loadStored(initialTopicRef.current);
  }, [loadStored]);

  const pollJobUntilComplete = async (jobId, statusUrl) => {
    for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
      if (!isMountedRef.current) return null;

      const resp = await apiFetch(statusUrl || `/api/jobs/${encodeURIComponent(jobId)}`);
      const job = (await readJson(resp)) || {};
      if (!resp.ok) {
        setNotice({ kind: 'error', ...describeApiError(job, resp.status, 'Could not check the job.') });
        return null;
      }
      if (job.state === 'PROGRESS' && job.progress) {
        setBusy((prev) => (prev ? { ...prev, progress: job.progress } : prev));
      } else if (job.state === 'SUCCESS') {
        return job.result || {};
      } else if (job.state === 'FAILURE') {
        setNotice({
          kind: 'error',
          title: 'Analysis failed',
          message: job.error || 'The worker reported an error.',
          requestId: job.request_id,
        });
        return null;
      }
    }
    setNotice({
      kind: 'info',
      title: 'Still running',
      message: `Job ${jobId} is still running in the background. Use “View stored” again shortly.`,
    });
    return null;
  };

  const startAnalysis = async (currentTopic) => {
    setNotice(null);
    setResult(null);
    setBusy({ kind: 'analyze', topic: currentTopic, numDocuments });

    try {
      const resp = await apiFetch(`/api/analyze/${encodeURIComponent(currentTopic)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ num_documents: Number(numDocuments) }),
      });
      const payload = (await readJson(resp)) || {};
      if (!resp.ok) {
        const described = describeApiError(payload, resp.status, `Request failed (${resp.status}).`);
        const signedOut = handleAuthFailure(described);
        setNotice({
          kind: 'error',
          ...described,
          offerSignIn: signedOut || described.code === 'insufficient_scope',
        });
        return;
      }

      let jobResult = payload.result || {};
      if (resp.status === 202 && payload.job_id) {
        jobResult = await pollJobUntilComplete(payload.job_id, payload.status_url);
        if (!jobResult) return;
      }

      const found = await showDocuments(currentTopic);
      const failedNote = jobResult.failed
        ? ` ${jobResult.failed} paper(s) could not be analyzed (${jobResult.last_error}).`
        : '';
      const trlNote = jobResult.trl_not_applicable
        ? ` ${jobResult.trl_not_applicable} paper(s) got no TRL (reviews, surveys and similar).`
        : '';
      const usageText = formatUsage(jobResult.llm_usage);
      const usageNote = usageText ? ` ${usageText}.` : '';
      setNotice({
        kind: found ? 'success' : 'info',
        title: 'Analysis complete',
        message: `${jobResult.message || 'Done.'}${failedNote}${trlNote}${usageNote}`,
      });
      loadTopics();
    } catch {
      setNotice({ kind: 'error', ...describeApiError(null, 0) });
    } finally {
      if (isMountedRef.current) setBusy(null);
    }
  };

  const handleAnalyze = () => {
    if (isBusy) return;
    if (!canAnalyze) {
      setNotice({
        kind: 'info',
        title: 'Running a new analysis needs the operator API key',
        message:
          'An analysis fetches fresh papers from arXiv and calls the model, so this public demo is read-only. You can open any stored topic, such as the examples above, without a key.',
        offerSignIn: true,
      });
      return;
    }
    const currentTopic = topic.trim();
    if (!currentTopic) {
      setNotice({ kind: 'error', title: 'Enter a topic', message: 'Type a technology topic to analyze.' });
      return;
    }
    startAnalysis(currentTopic);
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    if (!isBusy) loadStored(topic);
  };

  let modeLabel = 'Signed out';
  if (isAuthenticated) modeLabel = 'Operator';
  else if (!authRequired) modeLabel = 'Open access';
  else if (hasDemoToken()) modeLabel = 'Read-only demo';

  let hint = 'Sign in with the operator API key to view or run analyses.';
  if (isDemo) {
    hint =
      'Read-only demo: anyone can view stored analyses. Running a new one (20–30 s; calls arXiv and the model) needs the operator API key.';
  } else if (canAnalyze) {
    hint =
      '“Analyze topic” fetches new arXiv papers and runs the model (20–30 s). “View stored” only reads what is already saved.';
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <BrandMark />
            <span className="brand-text">
              <span className="brand-name">AETOS</span>
              <span className="brand-tag">Technology intelligence</span>
            </span>
          </div>
          <nav className="topbar-links" aria-label="Project links">
            <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
              Source
              <ExternalIcon />
            </a>
            <a href={DESIGN_DOC_URL} target="_blank" rel="noopener noreferrer">
              Design doc
              <ExternalIcon />
            </a>
          </nav>
          <div className="mode">
            <ThemeToggle preference={themePreference} onChange={setThemePreference} />
            <span className={`mode-pill ${isAuthenticated ? 'mode-pill-operator' : ''}`}>
              <span className="mode-dot" aria-hidden="true" />
              {modeLabel}
            </span>
            {isAuthenticated ? (
              <button type="button" className="btn btn-ghost btn-small" onClick={handleSignOut}>
                Sign out
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-ghost btn-small"
                aria-expanded={showSignIn}
                aria-controls="operator-sign-in"
                onClick={() => setShowSignIn((v) => !v)}
              >
                Operator sign-in
              </button>
            )}
          </div>
        </div>
      </header>

      {showSignIn && !isAuthenticated && (
        <section id="operator-sign-in" className="signin" aria-label="Operator sign-in">
          <form className="signin-form" onSubmit={handleSignIn}>
            <div className="signin-copy">
              <strong>Operator sign-in</strong>
              <span>
                Paste the API key to get a short-lived token for running analyses. The key is sent
                once and not stored; the token is kept in this tab&apos;s session storage.
              </span>
            </div>
            <div className="signin-controls">
              <label className="sr-only" htmlFor="api-key">
                API key
              </label>
              <input
                id="api-key"
                ref={apiKeyRef}
                type="password"
                autoComplete="off"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="API key"
                disabled={signingIn}
              />
              <button type="submit" className="btn btn-primary" disabled={signingIn}>
                {signingIn ? 'Signing in…' : 'Sign in'}
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => setShowSignIn(false)}>
                Cancel
              </button>
            </div>
            {signInError && (
              <p className="signin-error" role="alert">
                {signInError}
              </p>
            )}
          </form>
        </section>
      )}

      <main>
        <div className="hero">
          <div className="hero-inner">
            <section className="intro" aria-labelledby="page-title">
              <p className="eyebrow">
                arXiv papers <span className="eyebrow-sep">/</span> model extraction{' '}
                <span className="eyebrow-sep">/</span> computed analytics
              </p>
              <h1 id="page-title">Technology intelligence from arXiv papers</h1>
              <p className="intro-text">
                AETOS ingests arXiv papers on a technology topic, has a language model extract each
                paper&apos;s technologies and readiness level (TRL), checked against its abstract, and
                computes publication curves, technology co-occurrence and TRL trends deterministically
                from those records. The model&apos;s only other job is a topic synthesis in which every
                signal cites the papers it came from.
              </p>
              <div className="examples">
                <span className="examples-label" id="examples-label">
                  Try a stored analysis
                </span>
                <div className="chips" role="group" aria-labelledby="examples-label">
                  {exampleTopics.map((item) => (
                    <button
                      key={item.topic}
                      type="button"
                      className={`chip ${result?.topic === item.topic ? 'chip-active' : ''}`}
                      aria-pressed={result?.topic === item.topic}
                      onClick={() => loadStored(item.topic)}
                      disabled={isBusy}
                    >
                      {item.topic}
                      {typeof item.document_count === 'number' && (
                        <span className="chip-count">
                          {item.document_count} {item.document_count === 1 ? 'paper' : 'papers'}
                        </span>
                      )}
                    </button>
                  ))}
                </div>
              </div>
            </section>

            <section className="search card" aria-label="Search">
              <form className="search-form" onSubmit={handleSubmit}>
                <div className="field field-topic">
                  <label htmlFor="topic-input">Topic</label>
                  <div className="input-wrap">
                    <SearchIcon />
                    <input
                      id="topic-input"
                      type="text"
                      value={topic}
                      onChange={(e) => setTopic(e.target.value)}
                      placeholder="e.g. photonics"
                      maxLength={100}
                      disabled={isBusy}
                    />
                  </div>
                </div>
                {canAnalyze && (
                  <div className="field field-count">
                    <label htmlFor="doc-count">Papers to fetch</label>
                    <select
                      id="doc-count"
                      value={numDocuments}
                      onChange={(e) => setNumDocuments(Number(e.target.value))}
                      disabled={isBusy}
                    >
                      {DOC_COUNT_OPTIONS.map((n) => (
                        <option key={n} value={n}>
                          {n}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                <div className="search-actions">
                  <button
                    type="submit"
                    className={`btn ${canAnalyze ? 'btn-secondary' : 'btn-primary'}`}
                    disabled={isBusy || !topic.trim()}
                  >
                    {busyKind === 'load' ? 'Loading…' : 'View stored'}
                  </button>
                  <button
                    type="button"
                    className={`btn ${canAnalyze ? 'btn-primary' : 'btn-secondary btn-locked'}`}
                    onClick={handleAnalyze}
                    disabled={isBusy}
                    aria-describedby="analyze-hint"
                  >
                    {!canAnalyze && <LockIcon />}
                    {busyKind === 'analyze' ? 'Analyzing…' : 'Analyze topic'}
                    {!canAnalyze && <span className="btn-note">needs API key</span>}
                  </button>
                </div>
              </form>
              <p className="search-hint" id="analyze-hint">
                <InfoIcon />
                <span>
                  {hint} A topic shows the papers analyzed for it, plus any stored paper whose title or
                  extracted technologies mention it.
                </span>
              </p>
            </section>
          </div>
        </div>

        <div className="page">
          <ProgressPanel busy={busy} elapsed={elapsed} />
          <Notice notice={notice} onSignIn={() => setShowSignIn(true)} />

          {result && !isBusy && (
            <section
              ref={resultsRef}
              className="results"
              aria-label={`Results for ${result.topic}`}
            >
              {result.documents.length > 0 ? (
                <>
                  <AnalyticsDashboard topic={result.topic} />
                  <DocumentList documents={result.documents} />
                </>
              ) : (
                <div className="empty-state empty-state-start fade-in">
                  <span className="empty-icon" aria-hidden="true">
                    <SearchIcon />
                  </span>
                  <div>
                    <h2>No stored papers match “{result.topic}”</h2>
                    <p>
                      Try one of the example topics above
                      {canAnalyze ? ', or run a new analysis for this topic.' : '.'}
                    </p>
                  </div>
                </div>
              )}
            </section>
          )}

          {!result && !isBusy && !notice && (
            <div className="empty-state empty-state-start">
              <span className="empty-icon" aria-hidden="true">
                <ChartIcon />
              </span>
              <p className="empty-lead">
                Pick an example topic above to see its synthesis, charts and per-paper details.
              </p>
              <ul className="feature-list" aria-label="What a stored analysis shows">
                <li>
                  <SourceBadge kind="model" />
                  <strong>Topic synthesis</strong>
                  Emerging signals, each citing the papers it came from.
                </li>
                <li>
                  <SourceBadge kind="deterministic" />
                  <strong>Publication curve and TRL trend</strong>
                  Charts computed from the stored records.
                </li>
                <li>
                  <SourceBadge kind="deterministic" />
                  <strong>Technology co-occurrence</strong>
                  Technology pairs named in the same paper.
                </li>
              </ul>
            </div>
          )}
        </div>
      </main>

      <footer className="footer">
        <div className="footer-inner">
          <span className="footer-brand">AETOS</span>
          <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
            github.com/Caravaleer/Aetos
          </a>
          <a href={DESIGN_DOC_URL} target="_blank" rel="noopener noreferrer">
            Architecture
          </a>
        </div>
      </footer>
    </div>
  );
}

export default App;
