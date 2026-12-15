import React, { useState } from 'react';
import { ChevronIcon, ModelIcon } from './Icons';

const MAX_AUTHORS_COLLAPSED = 3;

const isPresent = (value) =>
  value !== null && value !== undefined && String(value).trim() !== '' && String(value).trim() !== 'N/A';

export function formatDate(published) {
  const raw = published && typeof published === 'object' ? published.$date : published;
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return String(raw);
  return date.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
}

const SOURCE_LABELS = { arxiv: 'arXiv', google_patents: 'Google Patents' };

const GroundingBadge = ({ status, score }) => {
  if (!status) return null;
  const pct = typeof score === 'number' ? `${Math.round(score * 100)}% grounded` : null;
  return (
    <span
      className={`badge badge-grounding badge-grounding-${status}`}
      title="Share of model-extracted items found in the paper's abstract"
    >
      <span className="badge-dot" aria-hidden="true" />
      {status}
      {pct ? ` · ${pct}` : ''}
    </span>
  );
};

const TrlMeter = ({ value }) => {
  const level = Number(value);
  if (!Number.isFinite(level)) return null;
  return (
    <span className="trl-meter" aria-hidden="true">
      {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((step) => (
        <i key={step} className={step <= level ? 'on' : undefined} />
      ))}
    </span>
  );
};

// Documents stored before trl_applicable existed carry an integer TRL, so a
// missing flag means a TRL applies.
export const isTrlApplicable = (doc) => doc?.trl_applicable !== false;

const TrlBadge = ({ doc }) => {
  if (!isTrlApplicable(doc)) {
    const reason = isPresent(doc.trl_not_applicable_reason) ? doc.trl_not_applicable_reason : null;
    return (
      <span
        className="badge badge-trl badge-trl-na"
        title="No Technology Readiness Level: the paper presents no single technology whose maturity can be judged (for example a review, survey or roadmap)"
      >
        TRL n/a{reason ? ` · ${reason}` : ''}
      </span>
    );
  }
  return (
    <span className="badge badge-trl" title="Technology Readiness Level, 1 (basic research) to 9 (proven in operation)">
      <span>
        TRL {doc.TRL ?? 'n/a'}
        <span className="badge-trl-scale">/9</span>
      </span>
      <TrlMeter value={doc.TRL} />
    </span>
  );
};

const DetailRow = ({ label, children }) => (
  <div className="detail-row">
    <dt>{label}</dt>
    <dd>{children}</dd>
  </div>
);

const PaperCard = ({ doc, index, expanded, onToggle }) => {
  const docKey = doc.doc_id || doc.id || doc._id?.$oid || `doc-${index}`;
  const linkUrl = doc.source_url || doc.id;
  const hasLink = linkUrl && String(linkUrl).startsWith('http');
  const authors = Array.isArray(doc.authors) ? doc.authors : [];
  const shownAuthors = authors.slice(0, MAX_AUTHORS_COLLAPSED).join(', ');
  const moreAuthors = authors.length - MAX_AUTHORS_COLLAPSED;
  const technologies = Array.isArray(doc.technologies) ? doc.technologies : [];
  const relationships = Array.isArray(doc.key_relationships) ? doc.key_relationships : [];
  const detailsId = `paper-details-${docKey}`;
  const date = formatDate(doc.published);

  return (
    <article className="paper card">
      <h3 className="paper-title">
        {hasLink ? (
          <a href={linkUrl} target="_blank" rel="noopener noreferrer">
            {doc.title}
          </a>
        ) : (
          doc.title
        )}
      </h3>
      <p className="paper-meta">
        {[
          date,
          SOURCE_LABELS[doc.source] || doc.source,
          authors.length > 0 && `${shownAuthors}${moreAuthors > 0 ? ` +${moreAuthors} more` : ''}`,
        ]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <div className="badge-row">
        <TrlBadge doc={doc} />
        <GroundingBadge status={doc.guardrail_status} score={doc.grounding_score} />
      </div>
      <p className="paper-summary">{doc.strategic_summary || 'No summary extracted.'}</p>

      <button
        type="button"
        className="btn btn-link"
        aria-expanded={expanded}
        aria-controls={detailsId}
        onClick={onToggle}
      >
        {expanded ? 'Hide details' : 'Show details'}
        <ChevronIcon />
      </button>

      {expanded && (
        <dl className="paper-details" id={detailsId}>
          {doc.TRL_justification && (
            <DetailRow label={isTrlApplicable(doc) ? 'Why this TRL' : 'Why no TRL'}>
              {doc.TRL_justification}
            </DetailRow>
          )}
          <DetailRow label="Technologies">
            {technologies.length > 0 ? (
              <ul className="tag-list">
                {technologies.map((t, i) => (
                  <li key={`${docKey}-tech-${i}`} className="tag">
                    {t}
                  </li>
                ))}
              </ul>
            ) : (
              <span className="muted">None extracted.</span>
            )}
          </DetailRow>
          <DetailRow label="Relationships">
            {relationships.length > 0 ? (
              <ul className="relations-list">
                {relationships.map((r, i) => (
                  <li key={`${docKey}-rel-${i}`}>
                    <strong>{r.subject}</strong> {r.relationship} <strong>{r.object}</strong>
                  </li>
                ))}
              </ul>
            ) : (
              <span className="muted">None extracted.</span>
            )}
          </DetailRow>
          {isPresent(doc.provider_company) && (
            <DetailRow label="Organizations">{doc.provider_company}</DetailRow>
          )}
          {isPresent(doc.country) && <DetailRow label="Country">{doc.country}</DetailRow>}
          {isPresent(doc.funding_details) && <DetailRow label="Funding">{doc.funding_details}</DetailRow>}
          {authors.length > MAX_AUTHORS_COLLAPSED && (
            <DetailRow label="All authors">{authors.join(', ')}</DetailRow>
          )}
        </dl>
      )}
    </article>
  );
};

export function trlCountNote(total, notApplicable) {
  const scored = total - notApplicable;
  if (scored === 0) {
    return 'None of these papers has a TRL: each is a review, survey or similar paper where a TRL does not apply.';
  }
  const rest =
    notApplicable === 1
      ? 'the other is a review, survey or similar paper'
      : `the other ${notApplicable} are reviews, surveys or similar papers`;
  return `${scored} of ${total} papers ${scored === 1 ? 'has' : 'have'} a TRL; ${rest} where a TRL does not apply.`;
}

const DocumentList = ({ documents }) => {
  const [expanded, setExpanded] = useState(() => new Set());
  if (!Array.isArray(documents) || documents.length === 0) return null;

  const keys = documents.map((doc, i) => doc.doc_id || doc.id || `doc-${i}`);
  const allExpanded = keys.every((k) => expanded.has(k));
  const notApplicable = documents.filter((doc) => !isTrlApplicable(doc)).length;

  const toggle = (key) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <section className="papers fade-in" aria-labelledby="papers-heading">
      <div className="section-head">
        <h2 id="papers-heading">
          Papers <span className="count">{documents.length}</span>
        </h2>
        <span className="source-badge source-badge-model">
          <ModelIcon />
          Model-extracted
        </span>
        <button
          type="button"
          className="btn btn-link section-head-action"
          onClick={() => setExpanded(allExpanded ? new Set() : new Set(keys))}
        >
          {allExpanded ? 'Collapse all' : 'Expand all'}
        </button>
      </div>
      <p className="section-note">
        TRL, summary, technologies and relationships are extracted by the model and schema-checked;
        entities not found in the paper&apos;s abstract are removed. The grounding badge shows the
        share of extracted items that were found.
        {notApplicable > 0 && (
          <span data-testid="trl-scored-count"> {trlCountNote(documents.length, notApplicable)}</span>
        )}
      </p>
      <div className="paper-list">
        {documents.map((doc, index) => (
          <PaperCard
            key={keys[index]}
            doc={doc}
            index={index}
            expanded={expanded.has(keys[index])}
            onToggle={() => toggle(keys[index])}
          />
        ))}
      </div>
    </section>
  );
};

export default DocumentList;
