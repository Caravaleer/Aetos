import React, { useState, useEffect } from 'react';
import { Line } from 'react-chartjs-2';
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Tooltip,
  Legend,
  Filler,
} from 'chart.js';
import { apiFetch, describeApiError } from './apiClient';
import { formatGeneratedAt, formatUsage } from './usage';

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Tooltip, Legend, Filler);

const COLORS = {
  series1: '#257de0',
  series1Fill: 'rgba(37, 125, 224, 0.12)',
  series2: '#f47230',
  text: '#57606a',
  grid: 'rgba(27, 31, 36, 0.08)',
};

const COLLAPSED_PAIRS = 8;

const baseOptions = {
  responsive: true,
  maintainAspectRatio: false,
  interaction: { mode: 'index', intersect: false },
  plugins: {
    legend: { display: false },
    tooltip: { backgroundColor: '#1b1f24', padding: 10 },
  },
  scales: {
    x: { ticks: { color: COLORS.text }, grid: { display: false } },
    y: {
      beginAtZero: true,
      ticks: { color: COLORS.text, precision: 0 },
      grid: { color: COLORS.grid },
    },
  },
};

const trlOptions = {
  ...baseOptions,
  plugins: {
    ...baseOptions.plugins,
    legend: {
      display: true,
      position: 'bottom',
      labels: { color: COLORS.text, boxWidth: 18, boxHeight: 2 },
    },
  },
  scales: {
    ...baseOptions.scales,
    // TRL is defined on 1..9; a fixed scale keeps small changes from looking dramatic.
    y: {
      min: 1,
      max: 9,
      ticks: { color: COLORS.text, stepSize: 1 },
      grid: { color: COLORS.grid },
    },
  },
};

export const SourceBadge = ({ kind }) => (
  <span className={`source-badge source-badge-${kind === 'deterministic' ? 'computed' : 'model'}`}>
    {kind === 'deterministic' ? 'Computed' : 'Model-generated'}
  </span>
);

const isHttp = (url) => Boolean(url) && String(url).startsWith('http');

const CitationLinks = ({ sources }) => {
  if (!Array.isArray(sources) || sources.length === 0) return null;
  return (
    <span className="citations">
      {sources.map((src) => {
        const label = `[${src.ref}]`;
        const title = src.title || 'Source document';
        return isHttp(src.source_url) ? (
          <a
            key={`src-${src.ref}`}
            className="citation"
            href={src.source_url}
            target="_blank"
            rel="noopener noreferrer"
            title={title}
            aria-label={`Source ${src.ref}: ${title}`}
          >
            {label}
          </a>
        ) : (
          <span key={`src-${src.ref}`} className="citation" title={title}>
            {label}
          </span>
        );
      })}
    </span>
  );
};

// Every source cited by at least one signal, in reference order.
function collectCitedSources(signals) {
  const byRef = new Map();
  (signals || []).forEach((item) =>
    (item.sources || []).forEach((src) => {
      if (!byRef.has(src.ref)) byRef.set(src.ref, src);
    })
  );
  return [...byRef.values()].sort((a, b) => a.ref - b.ref);
}

const SynthesisCard = ({ synthesis }) => {
  if (!synthesis) return null;
  const ok = synthesis.status === 'ok' && synthesis.overall_summary;
  const removedCount =
    (synthesis.unverified_signals || []).length + (synthesis.unverified_key_players || []).length;
  const groundingPct = Math.round((synthesis.grounding_score || 0) * 100);
  const signals = synthesis.emerging_signals || [];
  const players = synthesis.key_players || [];
  const cited = collectCitedSources(signals);
  const usageText = formatUsage(synthesis.usage);
  const generatedText = formatGeneratedAt(synthesis.generated_at);

  return (
    <section className="card synthesis" aria-labelledby="synthesis-heading">
      <div className="card-head">
        <h3 id="synthesis-heading">Topic synthesis</h3>
        <SourceBadge kind="model" />
      </div>
      {ok ? (
        <>
          <p className="synthesis-summary">{synthesis.overall_summary}</p>
          <p className="provenance-note">
            Written by {synthesis.model || 'the model'} from the newest stored abstracts. Grounding:{' '}
            {groundingPct}% of checks passed ({synthesis.guardrail_status}); {removedCount}{' '}
            unsupported item(s) removed.
          </p>
          {(generatedText || usageText) && (
            <p className="provenance-note usage-note" data-testid="synthesis-usage">
              {generatedText && (
                <>
                  Generated {generatedText}
                  {synthesis.cached ? ' (cached; regenerated when the stored papers change)' : ''}.
                </>
              )}
              {usageText && <> Cost to generate: {usageText}.</>}
            </p>
          )}
          {signals.length > 0 && (
            <>
              <h4>Emerging signals</h4>
              <ul className="signal-list">
                {signals.map((item, i) => (
                  <li key={`sig-${i}`}>
                    {item.signal} <CitationLinks sources={item.sources} />
                  </li>
                ))}
              </ul>
            </>
          )}
          {cited.length > 0 && (
            <>
              <h4>Cited papers</h4>
              <ol className="cited-list">
                {cited.map((src) => (
                  <li key={`cited-${src.ref}`}>
                    <span className="cited-ref">[{src.ref}]</span>{' '}
                    {isHttp(src.source_url) ? (
                      <a href={src.source_url} target="_blank" rel="noopener noreferrer">
                        {src.title || src.source_url}
                      </a>
                    ) : (
                      src.title || 'Untitled source'
                    )}
                  </li>
                ))}
              </ol>
            </>
          )}
          {players.length > 0 && (
            <>
              <h4>Organizations named in the sources</h4>
              <ul className="tag-list">
                {players.map((player, i) => (
                  <li key={`player-${i}`} className="tag">
                    {player}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      ) : (
        <p className="muted">
          The synthesis{' '}
          {synthesis.status === 'unavailable' ? 'is not configured on this server' : 'failed'}
          {synthesis.error ? `: ${synthesis.error}` : '.'} The computed charts below are unaffected.
        </p>
      )}
    </section>
  );
};

const ConvergenceCard = ({ pairs, note }) => {
  const [showAll, setShowAll] = useState(false);
  const visible = showAll ? pairs : pairs.slice(0, COLLAPSED_PAIRS);
  return (
    <section className="card" aria-labelledby="convergence-heading">
      <div className="card-head">
        <h3 id="convergence-heading">Technology co-occurrence</h3>
        <SourceBadge kind="deterministic" />
      </div>
      {pairs.length > 0 ? (
        <>
          <table className="pair-table">
            <thead>
              <tr>
                <th scope="col">Technologies named in the same paper</th>
                <th scope="col" className="num">
                  Papers
                </th>
              </tr>
            </thead>
            <tbody>
              {visible.map((item, i) => (
                <tr key={`conv-${i}`}>
                  <td>
                    {item.tech_1} <span className="pair-sep">+</span> {item.tech_2}
                  </td>
                  <td className="num">{item.strength}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {pairs.length > COLLAPSED_PAIRS && (
            <button type="button" className="btn btn-link" onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'Show fewer' : `Show all ${pairs.length} pairs`}
            </button>
          )}
        </>
      ) : (
        <p className="muted">Not enough co-occurring technologies yet.</p>
      )}
      {note && <p className="provenance-note">{note}</p>}
    </section>
  );
};

const ChartCard = ({ id, title, note, empty, children }) => (
  <section className="card chart-card" aria-labelledby={id}>
    <div className="card-head">
      <h3 id={id}>{title}</h3>
      <SourceBadge kind="deterministic" />
    </div>
    {empty ? (
      <p className="muted chart-empty">{empty}</p>
    ) : (
      <div className="chart-wrapper">{children}</div>
    )}
    {note && <p className="provenance-note">{note}</p>}
  </section>
);

const LoadingCards = ({ topic }) => (
  <div className="analytics" aria-busy="true">
    <p className="loading-line" role="status">
      <span className="spinner spinner-small" aria-hidden="true" /> Loading synthesis and charts for
      “{topic}”…
    </p>
    <div className="skeleton skeleton-tall" />
    <div className="chart-grid">
      <div className="skeleton" />
      <div className="skeleton" />
    </div>
  </div>
);

const AnalyticsDashboard = ({ topic }) => {
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!topic) return undefined;
    let cancelled = false;

    const fetchAnalytics = async () => {
      setLoading(true);
      setError(null);
      setPayload(null);
      try {
        const response = await apiFetch(`/api/analytics/synthesis/${encodeURIComponent(topic)}`);
        const data = await response.json().catch(() => null);
        if (cancelled) return;
        if (response.ok && data) setPayload(data);
        else setError(describeApiError(data, response.status, 'Unable to load analytics.'));
      } catch {
        if (!cancelled) setError(describeApiError(null, 0));
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    fetchAnalytics();
    return () => {
      cancelled = true;
    };
  }, [topic]);

  if (!topic) return null;
  if (loading) return <LoadingCards topic={topic} />;

  if (error) {
    return (
      <div className="analytics">
        <div className="notice notice-error" role="alert">
          <div className="notice-body">
            <strong className="notice-title">Charts unavailable: {error.title}</strong>
            <span>{error.message}</span>
            {error.requestId && <span className="notice-meta">Request ID: {error.requestId}</span>}
          </div>
        </div>
      </div>
    );
  }

  if (!payload || !payload.analytics) return null;

  const analytics = payload.analytics;
  const notes = analytics.notes || {};
  const sCurvePoints = Array.isArray(analytics.s_curve) ? analytics.s_curve : [];
  const trlData = analytics.trl_progression || {};
  const convergencePairs = Array.isArray(analytics.convergence) ? analytics.convergence : [];
  const history = Array.isArray(trlData.history) ? trlData.history : [];
  const forecast = Array.isArray(trlData.forecast) ? trlData.forecast : [];
  const synthesisModel = payload.synthesis?.model;
  const count = payload.document_count;

  const sCurveChartData = {
    labels: sCurvePoints.map((d) => d.year),
    datasets: [
      {
        label: 'Cumulative papers',
        data: sCurvePoints.map((d) => d.cumulative_count),
        borderColor: COLORS.series1,
        backgroundColor: COLORS.series1Fill,
        borderWidth: 2,
        pointRadius: 4,
        pointBackgroundColor: COLORS.series1,
        fill: true,
        tension: 0.3,
      },
    ],
  };

  // The trend line starts at the last observed year so the two series join visually.
  const lastIndex = history.length - 1;
  const trlProgressionData = {
    labels: [...history.map((d) => d.year), ...forecast.map((d) => d.year)],
    datasets: [
      {
        label: 'Mean TRL per year',
        data: history.map((d) => d.avg_trl),
        borderColor: COLORS.series1,
        backgroundColor: COLORS.series1,
        borderWidth: 2,
        pointRadius: 4,
      },
      {
        label: 'Linear trend (clamped to 1–9)',
        data: [
          ...history.map((d, i) => (i === lastIndex && forecast.length > 0 ? d.avg_trl : null)),
          ...forecast.map((d) => d.avg_trl),
        ],
        borderColor: COLORS.series2,
        backgroundColor: COLORS.series2,
        borderWidth: 2,
        borderDash: [6, 4],
        pointRadius: 3,
      },
    ],
  };

  return (
    <div className="analytics">
      <div className="results-head">
        <h2>
          {payload.topic || topic}
          <span className="count">
            {count} {count === 1 ? 'paper' : 'papers'}
          </span>
        </h2>
        <p className="legend-line">
          <span>
            <SourceBadge kind="deterministic" /> derived from the stored records by fixed code.
          </span>
          <span>
            <SourceBadge kind="model" /> written by {synthesisModel || 'the model'}; each signal
            links to the papers it cites.
          </span>
        </p>
      </div>

      <SynthesisCard synthesis={payload.synthesis} />

      <div className="chart-grid">
        <ChartCard
          id="scurve-heading"
          title="Publication curve"
          note={notes.s_curve}
          empty={sCurvePoints.length === 0 ? 'No dated papers available.' : ''}
        >
          <Line
            options={baseOptions}
            data={sCurveChartData}
            aria-label="Cumulative stored papers by publication year"
            role="img"
          />
        </ChartCard>
        <ChartCard
          id="trl-heading"
          title="TRL progression"
          note={notes.trl_progression}
          empty={history.length === 0 ? 'Not enough TRL records to compute a trend.' : ''}
        >
          <Line
            options={trlOptions}
            data={trlProgressionData}
            aria-label="Mean TRL per publication year with a linear trend"
            role="img"
          />
        </ChartCard>
      </div>

      <ConvergenceCard pairs={convergencePairs} note={notes.convergence} />
    </div>
  );
};

export default AnalyticsDashboard;
