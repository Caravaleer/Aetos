import React, { useState, useEffect } from 'react';
import { Line } from 'react-chartjs-2';
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler,
} from 'chart.js';
import { apiFetch, extractErrorMessage } from './apiClient';

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
);

const chartOptions = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: {
      position: 'top',
      labels: {
        color: '#e0e0e0',
      },
    },
  },
  scales: {
    x: {
      ticks: { color: '#e0e0e0' },
      grid: { color: 'rgba(255, 255, 255, 0.1)' },
    },
    y: {
      ticks: { color: '#e0e0e0' },
      grid: { color: 'rgba(255, 255, 255, 0.1)' },
    },
  },
};

const SourceBadge = ({ kind }) => (
  <span className={`source-badge source-badge-${kind}`}>
    {kind === 'deterministic' ? 'Computed' : 'Model-generated'}
  </span>
);

const SignalSources = ({ sources }) => {
  if (!Array.isArray(sources) || sources.length === 0) return null;
  return (
    <span className="signal-sources">
      {sources.map((src) => {
        const label = `[${src.ref}]`;
        const title = src.title || 'Source document';
        return src.source_url && String(src.source_url).startsWith('http') ? (
          <a
            key={`src-${src.ref}`}
            href={src.source_url}
            target="_blank"
            rel="noopener noreferrer"
            title={title}
          >
            {label}
          </a>
        ) : (
          <span key={`src-${src.ref}`} title={title}>
            {label}
          </span>
        );
      })}
    </span>
  );
};

const SynthesisCard = ({ synthesis }) => {
  if (!synthesis) return null;
  const ok = synthesis.status === 'ok' && synthesis.overall_summary;
  const removedCount =
    (synthesis.unverified_signals || []).length + (synthesis.unverified_key_players || []).length;
  const groundingPct = Math.round((synthesis.grounding_score || 0) * 100);

  return (
    <div className="card">
      <h3>
        Topic Synthesis <SourceBadge kind="model" />
      </h3>
      {ok ? (
        <div>
          <p className="provenance-note">
            Written by {synthesis.model || 'the model'} from the newest stored abstracts.
            Grounding: {groundingPct}% of checks passed ({synthesis.guardrail_status});{' '}
            {removedCount} unsupported item(s) removed.
          </p>
          <p>{synthesis.overall_summary}</p>
          <h5>Emerging signals (each cites its sources)</h5>
          <ul>
            {(synthesis.emerging_signals || []).map((item, i) => (
              <li key={`sig-${i}`}>
                {item.signal} <SignalSources sources={item.sources} />
              </li>
            ))}
          </ul>
          <h5>Organizations named in the sources</h5>
          <ul>
            {(synthesis.key_players || []).map((player, i) => (
              <li key={`player-${i}`}>{player}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p>
          Synthesis {synthesis.status === 'unavailable' ? 'is not configured' : 'failed'}
          {synthesis.error ? `: ${synthesis.error}` : '.'} The computed charts are unaffected.
        </p>
      )}
    </div>
  );
};

const AnalyticsDashboard = ({ topic }) => {
  const [payload, setPayload] = useState(null);
  const [errorMessage, setErrorMessage] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!topic) return undefined;

    let cancelled = false;

    const fetchAnalytics = async () => {
      setLoading(true);
      setErrorMessage('');
      try {
        const response = await apiFetch(
          `/api/analytics/synthesis/${encodeURIComponent(topic)}`
        );
        const data = await response.json().catch(() => null);
        if (!cancelled) {
          if (response.ok && data) {
            setPayload(data);
          } else {
            setErrorMessage(extractErrorMessage(data, 'Unable to load analytics data.'));
          }
        }
      } catch (error) {
        if (!cancelled) {
          setErrorMessage('Failed to load analytics data from the API.');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    fetchAnalytics();
    return () => {
      cancelled = true;
    };
  }, [topic]);

  if (!topic) {
    return null;
  }

  if (loading) {
    return (
      <div className="analytics-container">
        <p>Loading analytics for &ldquo;{topic}&rdquo;...</p>
      </div>
    );
  }

  if (errorMessage) {
    return (
      <div className="analytics-container">
        <h2>Analytics for &ldquo;{topic}&rdquo;</h2>
        <p className="analytics-error">{errorMessage}</p>
      </div>
    );
  }

  if (!payload || !payload.analytics) {
    return null;
  }

  const analytics = payload.analytics;
  const notes = analytics.notes || {};
  const sCurvePoints = Array.isArray(analytics.s_curve) ? analytics.s_curve : [];
  const trlData = analytics.trl_progression || { history: [], forecast: [] };
  const convergencePairs = Array.isArray(analytics.convergence) ? analytics.convergence : [];
  const history = Array.isArray(trlData.history) ? trlData.history : [];
  const forecast = Array.isArray(trlData.forecast) ? trlData.forecast : [];

  const sCurveChartData = {
    labels: sCurvePoints.map((d) => d.year),
    datasets: [
      {
        label: 'Cumulative documents',
        data: sCurvePoints.map((d) => d.cumulative_count),
        borderColor: '#4a9eff',
        backgroundColor: 'rgba(74, 158, 255, 0.2)',
        fill: true,
        tension: 0.35,
      },
    ],
  };

  const trlProgressionData = {
    labels: [...history.map((d) => d.year), ...forecast.map((d) => d.year)],
    datasets: [
      {
        label: 'Mean TRL per year',
        data: history.map((d) => d.avg_trl),
        borderColor: '#198754',
        fill: false,
        tension: 0.15,
      },
      {
        label: 'Linear trend (clamped to 1-9)',
        data: [...history.map(() => null), ...forecast.map((d) => d.avg_trl)],
        borderColor: '#ffc107',
        borderDash: [5, 5],
        fill: false,
        tension: 0.15,
      },
    ],
  };

  return (
    <div className="analytics-container">
      <h2>Analytics for &ldquo;{topic}&rdquo;</h2>
      <div className="provenance-strip">
        <span className="provenance-pill">Documents: {payload.document_count}</span>
        <span className="provenance-pill">Charts: computed from stored documents</span>
      </div>

      <div className="grid">
        <SynthesisCard synthesis={payload.synthesis} />

        <div className="card">
          <h3>
            Technology Co-occurrence <SourceBadge kind="deterministic" />
          </h3>
          <p className="provenance-note">{notes.convergence}</p>
          {convergencePairs.length > 0 ? (
            <ul>
              {convergencePairs.map((item, i) => (
                <li key={`conv-${i}`}>
                  {item.tech_1} &harr; {item.tech_2} ({item.strength} documents)
                </li>
              ))}
            </ul>
          ) : (
            <p>Not enough co-occurring technologies.</p>
          )}
        </div>

        <div className="card chart-card">
          <h3>
            Publication S-Curve <SourceBadge kind="deterministic" />
          </h3>
          <p className="provenance-note">{notes.s_curve}</p>
          <div className="chart-wrapper">
            {sCurvePoints.length > 0 ? (
              <Line options={chartOptions} data={sCurveChartData} />
            ) : (
              <p>No dated documents available.</p>
            )}
          </div>
        </div>

        <div className="card chart-card">
          <h3>
            TRL Progression <SourceBadge kind="deterministic" />
          </h3>
          <p className="provenance-note">{notes.trl_progression}</p>
          <div className="chart-wrapper">
            {history.length > 0 ? (
              <Line options={chartOptions} data={trlProgressionData} />
            ) : (
              <p>Not enough TRL records to compute progression.</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default AnalyticsDashboard;
