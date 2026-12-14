# AETOS dashboard

React front end for the AETOS API (Create React App, Chart.js).

What it does:

- The first screen explains the project and lists example topics from `GET /api/topics`
  (falling back to a built-in list). Clicking one loads its stored analysis; `?topic=<name>`
  in the URL does the same, so results can be linked.
- **View stored** reads existing documents and analytics without starting a job. This is
  all the read-only demo token can do; in that mode **Analyze topic** explains that running
  an analysis needs the operator API key instead of sending a request that would fail.
- **Analyze topic** (operator) sends `POST /api/analyze/<topic>` and shows a progress panel
  with elapsed time while the controls are disabled. On `202` it polls the returned
  `status_url` every 2 s until the job reaches `SUCCESS` or `FAILURE`; on `200`
  (`SYNC_FALLBACK=true` on the server) it uses the inline result.
- Results show the topic synthesis first, then the charts and co-occurrence table, then one
  collapsible card per paper (model-assigned TRL, summary, technologies, relationships and
  grounding status). Cards are labelled **Computed** (S-curve, TRL progression,
  co-occurrence, all from `analytics.py`) or **Model-generated** (topic synthesis, per-paper
  fields); synthesis signals link to the papers they cite.
- API error envelopes (`{"error": {type, code, message, request_id}}`) are shown as short
  messages with the request ID.
- Light and dark themes. The default follows the OS (`prefers-color-scheme`); the
  System/Light/Dark switch in the top bar overrides it and is saved in `localStorage`
  (`aetos-theme`). Every colour is a token in `src/App.css` (`:root` for light,
  `:root[data-theme='dark']` for dark); an inline script in `public/index.html` sets
  `data-theme` before first paint so there is no flash of the wrong theme.

## Configuration

Read at build/start time:

| Variable | Default | Purpose |
|---|---|---|
| `REACT_APP_API_BASE_URL` | `http://127.0.0.1:5000` | API origin. Must be listed in the server's `ALLOWED_ORIGINS`. |
| `REACT_APP_DEMO_TOKEN` | empty | Read-only token sent when no JWT is stored. Must match the server's `AETOS_DEMO_TOKEN`. Never put the full API key here: it would be embedded in the bundle. |

To run analyses, choose **Operator sign-in** and paste the server's `AETOS_API_KEY`. The dashboard
exchanges it for a JWT via `POST /api/auth/token` and keeps the JWT in `sessionStorage`; the
key itself is not stored.

## Scripts

```bash
npm install
REACT_APP_DEMO_TOKEN=local-demo-readonly npm start   # http://localhost:3000
npm test -- --watchAll=false
npm run build                                        # output in build/
```
