import React, { useState, useCallback, useEffect, useRef } from 'react';
import './App.css';
import AnalyticsDashboard from './AnalyticsDashboard';
import {
  apiFetch,
  clearStoredToken,
  exchangeApiKeyForToken,
  extractErrorMessage,
  getStoredToken,
  hasDemoToken,
} from './apiClient';

const POLL_INTERVAL_MS = 2000;
// Hosted builds set REACT_APP_MAX_DOCUMENTS to match the API's AETOS_MAX_DOCUMENTS
// (jobs run inline there, so each analysis must finish within the function limit).
const MAX_DOCUMENTS = Number(process.env.REACT_APP_MAX_DOCUMENTS) || 50;
const DOC_COUNT_OPTIONS = [5, 10, 20, 50].filter((n) => n <= MAX_DOCUMENTS);
const DEFAULT_DOCUMENTS = Math.min(20, MAX_DOCUMENTS);
const MAX_POLL_ATTEMPTS = 90;

function App() {
  const [topic, setTopic] = useState('');
  const [numDocuments, setNumDocuments] = useState(DEFAULT_DOCUMENTS);
  const [documents, setDocuments] = useState([]);
  const [status, setStatus] = useState('Enter a technology topic to begin intelligence analysis.');
  const [isLoading, setIsLoading] = useState(false);
  const [analyzedTopic, setAnalyzedTopic] = useState('');

  const [apiKeyInput, setApiKeyInput] = useState('');
  const [isAuthenticated, setIsAuthenticated] = useState(() => Boolean(getStoredToken()));
  const [authRequired, setAuthRequired] = useState(false);
  const [authMessage, setAuthMessage] = useState('');

  const isMountedRef = useRef(true);

  useEffect(() => {
    isMountedRef.current = true;
    const checkHealth = async () => {
      try {
        const res = await apiFetch('/api/healthz');
        if (res.ok) {
          const data = await res.json();
          if (isMountedRef.current) {
            setAuthRequired(Boolean(data.auth_required));
          }
        }
      } catch {
        // API may not be running yet during standalone render/tests
      }
    };
    checkHealth();
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const handleSignIn = async (event) => {
    event.preventDefault();
    if (!apiKeyInput.trim()) return;
    setAuthMessage('Authenticating...');
    try {
      await exchangeApiKeyForToken(apiKeyInput.trim());
      setIsAuthenticated(true);
      setApiKeyInput('');
      setAuthMessage('Signed in with JWT Bearer token.');
    } catch (error) {
      setAuthMessage(error.message || 'Sign-in failed.');
    }
  };

  const handleSignOut = () => {
    clearStoredToken();
    setIsAuthenticated(false);
    setAuthMessage('Signed out.');
  };

  const fetchDocuments = useCallback(async (currentTopic) => {
    if (!currentTopic) return false;
    try {
      const response = await apiFetch(`/api/documents/${encodeURIComponent(currentTopic)}`);
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        setStatus(extractErrorMessage(data, 'Error fetching documents.'));
        return false;
      }
      const docs = Array.isArray(data) ? data : [];
      setDocuments(docs);
      if (docs.length > 0) {
        setStatus(`Showing ${docs.length} stored documents for "${currentTopic}".`);
      } else {
        setStatus(`No stored documents for "${currentTopic}".`);
      }
      return docs.length > 0;
    } catch {
      setStatus('Error fetching documents. Is the AETOS API server running?');
      return false;
    }
  }, []);

  const pollJobUntilComplete = useCallback(async (jobId, statusUrl, currentTopic) => {
    for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
      if (!isMountedRef.current) return false;

      const resp = await apiFetch(statusUrl || `/api/jobs/${encodeURIComponent(jobId)}`);
      const job = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setStatus(extractErrorMessage(job, 'Failed to poll analysis job status.'));
        return false;
      }

      if (job.state === 'PROGRESS' && job.progress) {
        setStatus(
          `Analyzing "${currentTopic}" (${job.progress.current}/${job.progress.total}) — Job ${jobId}...`
        );
      } else if (job.state === 'SUCCESS') {
        const failedNote = job.result?.failed
          ? ` ${job.result.failed} document(s) failed: ${job.result.last_error}`
          : '';
        setStatus(`${job.result?.message || `Analysis complete for "${currentTopic}".`}${failedNote}`);
        return true;
      } else if (job.state === 'FAILURE') {
        setStatus(`Analysis job ${jobId} failed: ${job.error || 'Unknown worker error.'}`);
        return false;
      }
    }

    setStatus(`Analysis job ${jobId} is still running in the background. Try refreshing shortly.`);
    return false;
  }, []);

  const startAnalysis = async (currentTopic) => {
    setIsLoading(true);
    setDocuments([]);
    setAnalyzedTopic('');
    setStatus(`Submitting intelligence job for "${currentTopic}" (${numDocuments} docs)...`);

    try {
      const resp = await apiFetch(`/api/analyze/${encodeURIComponent(currentTopic)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ num_documents: Number(numDocuments) }),
      });

      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setStatus(extractErrorMessage(payload, `Request failed (${resp.status}).`));
        return;
      }

      if (resp.status === 202 && payload.job_id) {
        setStatus(`Queued async job ${payload.job_id} for "${currentTopic}". Polling progress...`);
        const completed = await pollJobUntilComplete(
          payload.job_id,
          payload.status_url,
          currentTopic
        );
        if (completed) {
          await fetchDocuments(currentTopic);
          setAnalyzedTopic(currentTopic);
        }
      } else {
        setStatus(payload?.result?.message || 'Analysis complete.');
        await fetchDocuments(currentTopic);
        setAnalyzedTopic(currentTopic);
      }
    } catch {
      setStatus('Error: Could not start analysis. Is the AETOS API server running?');
    } finally {
      if (isMountedRef.current) {
        setIsLoading(false);
      }
    }
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    if (topic.trim() && !isLoading) {
      startAnalysis(topic.trim());
    }
  };

  // Read-only path: show what is already stored without starting a job.
  const viewStoredResults = async () => {
    const currentTopic = topic.trim();
    if (!currentTopic || isLoading) return;
    setIsLoading(true);
    setAnalyzedTopic('');
    setStatus(`Loading stored documents for "${currentTopic}"...`);
    try {
      const found = await fetchDocuments(currentTopic);
      if (found) setAnalyzedTopic(currentTopic);
    } finally {
      if (isMountedRef.current) setIsLoading(false);
    }
  };

  const getTRLColor = (trl) => {
    if (!trl && trl !== 0) return '#6c757d';
    if (trl >= 7) return '#198754';
    if (trl >= 4) return '#ffc107';
    return '#dc3545';
  };

  const getGuardrailColor = (guardrailStatus) => {
    if (guardrailStatus === 'verified') return '#198754';
    if (guardrailStatus === 'partial') return '#d97706';
    return '#dc3545';
  };

  return (
    <div className="container">
      <header className="app-header">
        <h1>AETOS Technology Intelligence Platform</h1>
        <div className="auth-panel">
          {isAuthenticated ? (
            <div className="auth-status">
              <span className="auth-badge auth-badge-ok">JWT Active</span>
              <button type="button" className="btn-secondary" onClick={handleSignOut}>
                Sign Out
              </button>
            </div>
          ) : (
            <form className="auth-form" onSubmit={handleSignIn}>
              {hasDemoToken() && <span className="auth-badge">Read-only demo</span>}
              <input
                type="password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder={authRequired ? 'API key (needed to run analysis)' : 'Optional API key'}
                aria-label="API Key"
              />
              <button type="submit" className="btn-secondary">
                Authenticate
              </button>
            </form>
          )}
          {authMessage && <span className="auth-message">{authMessage}</span>}
        </div>
      </header>

      <div className="search-container">
        <form onSubmit={handleSubmit}>
          <input
            type="text"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="Enter a technology topic (e.g., quantum cryptography)..."
            disabled={isLoading}
          />
          <select
            aria-label="Document count"
            value={numDocuments}
            onChange={(e) => setNumDocuments(Number(e.target.value))}
            disabled={isLoading}
            className="doc-count-select"
          >
            {DOC_COUNT_OPTIONS.map((n) => (
              <option key={n} value={n}>{n} docs</option>
            ))}
          </select>
          <button type="submit" disabled={isLoading}>
            {isLoading ? 'Working...' : 'Analyze Topic'}
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={viewStoredResults}
            disabled={isLoading || !topic.trim()}
          >
            View Stored
          </button>
        </form>
      </div>

      <div className="status-bar">{status}</div>
      <p className="provenance-note">
        Per-document TRL, summary, technologies and relationships are extracted by the model and
        schema-checked; entities not found in the document&apos;s abstract are removed. The grounding
        badge shows the share of extracted items that were found.
      </p>

      <table>
        <thead>
          <tr>
            <th style={{ width: '50%' }}>Model Assessment &amp; Grounding</th>
            <th>Key Technologies & Relationships</th>
            <th>Source & Funding</th>
          </tr>
        </thead>
        <tbody>
          {documents && documents.length > 0 ? (
            documents.map((doc, index) => {
              const docKey = doc.doc_id || doc.id || doc._id?.$oid || `doc-${index}`;
              const linkUrl = doc.source_url || doc.id;
              const groundingScore =
                typeof doc.grounding_score === 'number'
                  ? `${Math.round(doc.grounding_score * 100)}% grounded`
                  : null;
              return (
                <tr key={docKey}>
                  <td>
                    <div className="doc-title">
                      {linkUrl && String(linkUrl).startsWith('http') ? (
                        <a href={linkUrl} target="_blank" rel="noopener noreferrer">
                          {doc.title}
                        </a>
                      ) : (
                        <span>{doc.title}</span>
                      )}
                    </div>
                    <div className="badge-row">
                      <span className="trl-badge" style={{ backgroundColor: getTRLColor(doc.TRL) }}>
                        TRL {doc.TRL ?? 'N/A'}
                      </span>
                      {doc.guardrail_status && (
                        <span
                          className="trl-badge"
                          style={{ backgroundColor: getGuardrailColor(doc.guardrail_status) }}
                        >
                          {doc.guardrail_status}
                          {groundingScore ? ` · ${groundingScore}` : ''}
                        </span>
                      )}
                      <span className="trl-justification">{doc.TRL_justification || ''}</span>
                    </div>
                    <p className="strategic-summary">{doc.strategic_summary || 'Not available.'}</p>
                  </td>
                  <td>
                    <strong>Technologies:</strong>
                    <ul className="tech-list">
                      {(doc.technologies || []).map((t, i) => (
                        <li key={`${docKey}-tech-${i}`}>{t}</li>
                      ))}
                    </ul>
                    <hr />
                    <strong>Key Relationships:</strong>
                    <ul className="relations-list">
                      {(doc.key_relationships || []).map((r, i) => (
                        <li key={`${docKey}-rel-${i}`}>
                          <strong>{r.subject}</strong> {r.relationship} <strong>{r.object}</strong>
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td>
                    <div className="source-details">
                      <p>
                        <strong>Country:</strong> {doc.country || 'N/A'}
                      </p>
                      <p>
                        <strong>Provider/Company:</strong> {doc.provider_company || 'N/A'}
                      </p>
                      <p>
                        <strong>Authors:</strong>{' '}
                        {doc.authors && doc.authors.length > 0 ? doc.authors.join(', ') : 'N/A'}
                      </p>
                      <p>
                        <strong>Date:</strong>{' '}
                        {doc.published?.$date
                          ? new Date(doc.published.$date).toLocaleDateString()
                          : doc.published || 'N/A'}
                      </p>
                      <p>
                        <strong>Funding:</strong> {doc.funding_details || 'N/A'}
                      </p>
                    </div>
                  </td>
                </tr>
              );
            })
          ) : (
            <tr>
              <td colSpan="3" style={{ textAlign: 'center' }}>
                No documents to display.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {documents.length > 0 && analyzedTopic && <AnalyticsDashboard topic={analyzedTopic} />}
    </div>
  );
}

export default App;
