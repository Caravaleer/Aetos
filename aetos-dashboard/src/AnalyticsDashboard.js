import React, { useState, useEffect, useMemo } from 'react';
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
import { compactNumber, formatGeneratedAt, formatUsage } from './usage';
import { useChartTheme } from './chartTheme';
import { ComputedIcon, ModelIcon } from './Icons';

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Tooltip, Legend, Filler);

const COLLAPSED_PAIRS = 8;

// Draws a hairline at the hovered x position so the shared tooltip has an anchor.
const crosshairPlugin = {
  id: 'crosshair',
  afterDatasetsDraw(chart, _args, options) {
    const active = chart.tooltip?.getActiveElements?.() || [];
    if (active.length === 0 || !options?.color) return;
    const { ctx, chartArea } = chart;
    const x = active[0].element.x;
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(x, chartArea.top);
    ctx.lineTo(x, chartArea.bottom);
    ctx.lineWidth = 1;
    ctx.strokeStyle = options.color;
    ctx.stroke();
    ctx.restore();
  },
};

const CHART_PLUGINS = [crosshairPlugin];

const trimNumber = (value) => (typeof value === 'number' ? String(Number(value.toFixed(2))) : value);

function buildOptions(theme, { trl = false } = {}) {
  const font = { family: theme.font, size: 12 };
  const ticks = { color: theme.axis, font, padding: 8 };
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    layout: { padding: { top: 6 } },
    plugins: {
      legend: { display: false },
      crosshair: { color: theme.tooltipBorder },
      tooltip: {
        backgroundColor: theme.tooltipBg,
        titleColor: theme.tooltipFg,
        bodyColor: theme.tooltipFg,
        footerColor: theme.tooltipMuted,
        borderColor: theme.tooltipBorder,
        borderWidth: 1,
        padding: 12,
        cornerRadius: 8,
        boxPadding: 6,
        caretSize: 6,
        usePointStyle: true,
        titleFont: { family: theme.font, size: 13, weight: '600' },
        bodyFont: { family: theme.font, size: 13 },
        callbacks: {
          label: (ctx) => ` ${ctx.dataset.label}: ${trimNumber(ctx.parsed.y)}`,
        },
      },
    },
    scales: {
      x: {
        // Half a category of padding at each end keeps the first and last points clear of the edges.
        offset: true,
        grid: { display: false },
        border: { color: theme.grid },
        ticks: { ...ticks, maxRotation: 0, autoSkipPadding: 12 },
      },
      // TRL is defined on 1..9; a fixed scale keeps small changes from looking dramatic.
      y: trl
        ? {
            min: 1,
            max: 9,
            border: { display: false },
            grid: { color: theme.grid },
            ticks: { ...ticks, stepSize: 1 },
          }
        : {
            beginAtZero: true,
            border: { display: false },
            grid: { color: theme.grid },
            ticks: { ...ticks, precision: 0, maxTicksLimit: 6 },
          },
    },
  };
}

const lineStyle = (color, theme) => ({
  borderColor: color,
  backgroundColor: color,
  borderWidth: 2,
  borderCapStyle: 'round',
  borderJoinStyle: 'round',
  pointRadius: 4,
  pointHoverRadius: 6,
  pointBackgroundColor: color,
  pointBorderColor: theme.pointRing,
  pointBorderWidth: 2,
  pointHoverBorderWidth: 2,
  pointHoverBorderColor: theme.pointRing,
});

export const SourceBadge = ({ kind }) => {
  const computed = kind === 'deterministic';
  return (
    <span className={`source-badge source-badge-${computed ? 'computed' : 'model'}`}>
      {computed ? <ComputedIcon /> : <ModelIcon />}
      {computed ? 'Computed' : 'Model-generated'}
    </span>
  );
};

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

const Stat = ({ label, value, unit, caption, source, meter }) => (
  <div className="stat">
    <dt>
      {label}
      <span
        className={`source-dot source-dot-${source}`}
        title={source === 'computed' ? 'Computed' : 'Reported for the model-generated synthesis'}
        aria-hidden="true"
      />
    </dt>
    <dd className="stat-value">
      {value}
      {unit && <span className="stat-unit">{unit}</span>}
    </dd>
    {caption && <dd className="stat-caption">{caption}</dd>}
    {typeof meter === 'number' && (
      <dd className="stat-meter" aria-hidden="true">
        <span style={{ width: `${Math.max(0, Math.min(100, meter))}%` }} />
      </dd>
    )}
  </div>
);

const StatTiles = ({ count, years, synthesis }) => {
  const ok = synthesis && synthesis.status === 'ok' && synthesis.overall_summary;
  const usage = synthesis?.usage;
  const hasUsage = usage && typeof usage === 'object' && usage.calls > 0;
  const groundingPct = Math.round((synthesis?.grounding_score || 0) * 100);
  const removedCount =
    (synthesis?.unverified_signals || []).length + (synthesis?.unverified_key_players || []).length;

  return (
    <dl className="stats fade-in fade-in-delay-1" aria-label="Key figures">
      <Stat
        label="Papers"
        value={count ?? '–'}
        caption={years ? `Published ${years}` : 'Stored for this topic'}
        source="computed"
      />
      {ok && (
        <Stat
          label="Synthesis grounding"
          value={groundingPct}
          unit="%"
          caption={`${synthesis.guardrail_status || 'checked'} · ${removedCount} removed`}
          source="model"
          meter={groundingPct}
        />
      )}
      {hasUsage && (
        <>
          <Stat label="Model calls" value={usage.calls} caption="To write the synthesis" source="model" />
          <Stat
            label="Tokens"
            value={compactNumber(Number(usage.total_tokens) || 0)}
            caption="Reported by the model API"
            source="model"
          />
          <Stat
            label="Model latency"
            value={(Number(usage.llm_latency_s) || 0).toFixed(1)}
            unit=" s"
            caption="Time spent in model calls"
            source="model"
          />
        </>
      )}
    </dl>
  );
};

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
  const hasAside = cited.length > 0 || players.length > 0;

  return (
    <section className="card synthesis fade-in fade-in-delay-2" aria-labelledby="synthesis-heading">
      <div className="card-head">
        <h3 id="synthesis-heading">Topic synthesis</h3>
        <SourceBadge kind="model" />
      </div>
      {ok ? (
        <div className={hasAside ? 'synthesis-grid' : undefined}>
          <div className="synthesis-main">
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
                    {synthesis.stale
                      ? ' from an earlier set of papers; it is refreshed when the operator next runs this topic'
                      : synthesis.cached
                        ? ' (cached; regenerated when the stored papers change)'
                        : ''}
                    .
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
          </div>
          {hasAside && (
            <div className="synthesis-aside">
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
                          <span>{src.title || 'Untitled source'}</span>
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
            </div>
          )}
        </div>
      ) : (
        <p className="muted">
          {synthesis.status === 'not_generated' ? (
            <>No synthesis has been generated for this topic yet; it is created when the operator runs an analysis.</>
          ) : (
            <>
              The synthesis{' '}
              {synthesis.status === 'unavailable' ? 'is not configured on this server' : 'failed'}
              {synthesis.error ? `: ${synthesis.error}` : '.'}
            </>
          )}{' '}
          The computed charts below are unaffected.
        </p>
      )}
    </section>
  );
};

const ConvergenceCard = ({ pairs, note }) => {
  const [showAll, setShowAll] = useState(false);
  const visible = showAll ? pairs : pairs.slice(0, COLLAPSED_PAIRS);
  const maxStrength = Math.max(1, ...pairs.map((item) => Number(item.strength) || 0));
  return (
    <section className="card fade-in fade-in-delay-3" aria-labelledby="convergence-heading">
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
                    <span className="pair-tech">{item.tech_1}</span> <span className="pair-sep">+</span>{' '}
                    <span className="pair-tech">{item.tech_2}</span>
                  </td>
                  <td className="num">
                    <span className="pair-strength">
                      <span className="pair-bar" aria-hidden="true">
                        <span style={{ width: `${((Number(item.strength) || 0) / maxStrength) * 100}%` }} />
                      </span>
                      <span className="pair-value">{item.strength}</span>
                    </span>
                  </td>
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

// Older API responses carry no counts (scored === null): keep the plain subtitle.
export function trlSubtitle(scored, notApplicable) {
  const base = 'Mean TRL per publication year, on the fixed 1–9 scale';
  if (scored === null || scored === undefined) return base;
  const total = scored + notApplicable;
  const counted = `${scored} of ${total} ${total === 1 ? 'paper' : 'papers'} scored`;
  return notApplicable > 0
    ? `${base} · ${counted}; ${notApplicable} without an applicable TRL`
    : `${base} · ${counted}`;
}

const ChartCard = ({ id, title, subtitle, note, empty, legend, children }) => (
  <section className="card chart-card" aria-labelledby={id}>
    <div className="card-head">
      <h3 id={id}>{title}</h3>
      <SourceBadge kind="deterministic" />
    </div>
    {subtitle && <p className="chart-subtitle">{subtitle}</p>}
    {empty ? (
      <p className="muted chart-empty">{empty}</p>
    ) : (
      <>
        <div className="chart-wrapper">{children}</div>
        {legend}
      </>
    )}
    {note && <p className="provenance-note">{note}</p>}
  </section>
);

const SkeletonCard = ({ chart = false }) => (
  <div className="card skeleton-card" aria-hidden="true">
    <div className="skeleton skeleton-title" />
    {chart ? (
      <div className="skeleton skeleton-chart" />
    ) : (
      <>
        <div className="skeleton skeleton-line w-90" />
        <div className="skeleton skeleton-line" />
        <div className="skeleton skeleton-line w-75" />
        <div className="skeleton skeleton-line w-60" />
      </>
    )}
  </div>
);

const LoadingCards = ({ topic }) => (
  <div className="analytics" aria-busy="true">
    <p className="loading-line" role="status">
      <span className="spinner spinner-small" aria-hidden="true" /> Loading synthesis and charts for
      “{topic}”…
    </p>
    <div className="stats" aria-hidden="true">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="skeleton skeleton-stat" />
      ))}
    </div>
    <SkeletonCard />
    <div className="chart-grid">
      <SkeletonCard chart />
      <SkeletonCard chart />
    </div>
  </div>
);

function yearSpan(points) {
  const years = points.map((d) => Number(d.year)).filter((y) => Number.isFinite(y));
  if (years.length === 0) return '';
  const first = Math.min(...years);
  const last = Math.max(...years);
  return first === last ? String(first) : `${first}–${last}`;
}

const AnalyticsDashboard = ({ topic }) => {
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const theme = useChartTheme();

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

  const baseOptions = useMemo(() => buildOptions(theme), [theme]);
  const trlOptions = useMemo(() => buildOptions(theme, { trl: true }), [theme]);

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
  const trlScored = Number.isFinite(trlData.scored_documents) ? trlData.scored_documents : null;
  const trlNotApplicable = Number(trlData.not_applicable_documents) || 0;
  const trlEmpty =
    trlScored === 0 && trlNotApplicable > 0
      ? 'No paper here has an applicable TRL: reviews, surveys and similar papers are not scored.'
      : 'Not enough TRL records to compute a trend.';
  const synthesisModel = payload.synthesis?.model;
  const count = payload.document_count;

  const sCurveChartData = {
    labels: sCurvePoints.map((d) => d.year),
    datasets: [
      {
        label: 'Cumulative papers',
        data: sCurvePoints.map((d) => d.cumulative_count),
        ...lineStyle(theme.series1, theme),
        backgroundColor: theme.series1Fill,
        fill: true,
        cubicInterpolationMode: 'monotone',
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
        ...lineStyle(theme.series1, theme),
      },
      {
        label: 'Linear trend (clamped to 1–9)',
        data: [
          ...history.map((d, i) => (i === lastIndex && forecast.length > 0 ? d.avg_trl : null)),
          ...forecast.map((d) => d.avg_trl),
        ],
        ...lineStyle(theme.series2, theme),
        borderDash: [6, 4],
        pointRadius: 3,
      },
    ],
  };

  const trlLegend = (
    <ul className="chart-legend" aria-label="Series">
      <li>
        <span className="legend-key legend-key-1" aria-hidden="true" />
        Mean TRL per year
      </li>
      {forecast.length > 0 && (
        <li>
          <span className="legend-key legend-key-2" aria-hidden="true" />
          Linear trend (clamped to 1–9)
        </li>
      )}
    </ul>
  );

  return (
    <div className="analytics">
      <div className="results-head fade-in">
        <span className="results-kicker">Stored analysis</span>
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

      <StatTiles count={count} years={yearSpan(sCurvePoints)} synthesis={payload.synthesis} />

      <SynthesisCard synthesis={payload.synthesis} />

      <div className="chart-grid fade-in fade-in-delay-3">
        <ChartCard
          id="scurve-heading"
          title="Publication curve"
          subtitle="Cumulative stored papers by publication year"
          note={notes.s_curve}
          empty={sCurvePoints.length === 0 ? 'No dated papers available.' : ''}
        >
          <Line
            options={baseOptions}
            data={sCurveChartData}
            plugins={CHART_PLUGINS}
            aria-label="Cumulative stored papers by publication year"
            role="img"
          />
        </ChartCard>
        <ChartCard
          id="trl-heading"
          title="TRL progression"
          subtitle={trlSubtitle(trlScored, trlNotApplicable)}
          note={notes.trl_progression}
          empty={history.length === 0 ? trlEmpty : ''}
          legend={trlLegend}
        >
          <Line
            options={trlOptions}
            data={trlProgressionData}
            plugins={CHART_PLUGINS}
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
