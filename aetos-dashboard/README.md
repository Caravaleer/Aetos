# AETOS dashboard

React front end for the AETOS API (Create React App, Chart.js).

What it does:

- **Analyze Topic** sends `POST /api/analyze/<topic>`. On `202` it polls the returned
  `status_url` every 2 s until the job reaches `SUCCESS` or `FAILURE`; on `200`
  (`SYNC_FALLBACK=true` on the server) it uses the inline result.
- **View Stored** reads existing documents and analytics without starting a job. This is
  all the read-only demo token can do.
- The documents table shows each record's model-assigned TRL, summary, technologies and
  relationships, with its grounding status and score.
- The analytics section labels each card **Computed** (S-curve, TRL progression,
  co-occurrence, all from `analytics.py`) or **Model-generated** (topic synthesis). Synthesis
  signals link to the source documents they cite.

## Configuration

Read at build/start time:

| Variable | Default | Purpose |
|---|---|---|
| `REACT_APP_API_BASE_URL` | `http://127.0.0.1:5000` | API origin. Must be listed in the server's `ALLOWED_ORIGINS`. |
| `REACT_APP_DEMO_TOKEN` | empty | Read-only token sent when no JWT is stored. Must match the server's `AETOS_DEMO_TOKEN`. Never put the full API key here: it would be embedded in the bundle. |

To run analyses, enter the server's `AETOS_API_KEY` in the API key field. The dashboard
exchanges it for a JWT via `POST /api/auth/token` and keeps the JWT in `sessionStorage`; the
key itself is not stored.

## Scripts

```bash
npm install
REACT_APP_DEMO_TOKEN=local-demo-readonly npm start   # http://localhost:3000
npm test -- --watchAll=false
npm run build                                        # output in build/
```
