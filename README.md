# Lifetime policy impact calculator

Interactive tool modelling the impact of UK budget policy reforms on a graduate over their working life.

## Local development

```bash
# Start the API (requires Python 3.12+)
cd backend && uvicorn main:app --reload --port 8000

# Open frontend/index.html in a browser
```

Or use the Makefile:
```bash
make dev
```

## Deployment

A merge to `main` triggers CI validation. Merges to `main` also deploy
outside this repository's workflows: a connected Vercel project publishes the
static frontend, and a Google Cloud Build trigger builds and deploys the Cloud
Run API (both ran on the merge of #21). The frontend can publish before the API
build finishes, or while a failed build waits for a fix. It shows the
aggregate results with the older API and enables the new controls and detail
tabs as their response fields become available. The manual steps below deploy
the API by hand.

### Backend (Google Cloud Run)

1. Build and push the Docker image:
```bash
cd backend
gcloud builds submit --tag gcr.io/YOUR_PROJECT/lifetime-impact-api
```

2. Deploy to Cloud Run:
```bash
gcloud run deploy lifetime-impact-api \
  --image gcr.io/YOUR_PROJECT/lifetime-impact-api \
  --platform managed \
  --region europe-west1 \
  --allow-unauthenticated
```

3. Note the service URL (e.g. `https://lifetime-impact-api-xxx.run.app`)

### Frontend (Vercel)

1. Update the API URL in `frontend/index.html`:
```javascript
window.API_URL = 'https://your-cloud-run-url.run.app';
```

2. Deploy to Vercel:
```bash
cd frontend
vercel --prod
```

Or connect the repo to Vercel and set the root directory to `frontend`.

### Environment variables

| Variable | Description | Default |
|----------|-------------|---------|
| `PORT` | Backend port (Cloud Run sets this automatically) | `8000` |
| `API_URL` | Backend URL for frontend | `http://localhost:8000` |

## Architecture

- **Backend**: FastAPI (Python) - runs the tax/benefit model calculations
- **Frontend**: Static HTML/JS with D3.js - no build step required
