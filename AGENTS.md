# AGENTS.md — Job Signal Scanner

## Project Purpose
Automated weekly scanner that finds job posts on Twitter/X and LinkedIn 
mentioning hiring for senior product design roles at B2B SaaS startups.
Outputs qualified leads to Google Sheets.

## Stack
- Python 3.11+
- Async throughout (asyncio + httpx)
- Playwright for LinkedIn scraping
- twscrape for Twitter collection
- Anthropic Claude API (Haiku model) for intent filtering
- gspread for Google Sheets output

## Project Structure
signal_scanner/
├── main.py              # orchestrator
├── config.py            # all keywords, prompts, thresholds
├── collectors/
│   ├── twitter_collector.py
│   └── linkedin_collector.py
├── filters/
│   └── intent_filter.py
├── storage/
│   └── sheets_writer.py
├── cookies/             # gitignored — session files go here
├── .env                 # gitignored — all credentials
├── requirements.txt
└── AGENTS.md

## Credentials Pattern
All secrets via python-dotenv from .env file.
Never hardcode keys. Always os.getenv().

## Commands
Install: pip install -r requirements.txt --break-system-packages
Install playwright: playwright install chromium
Run scanner: python main.py
Run single module test: python -m collectors.twitter_collector

## Conventions
- All async functions, no sync blocking
- Human-paced delays: random.uniform(8, 15) between requests
- Graceful error handling — one failed query should not crash full run
- Print progress at each step with [Module] prefix
- All output structured as List[Dict] with consistent keys across sources
```

---

### Step 4 — Dispatch Parallel Agents in Manager View

This is where Antigravity earns its place. In Manager View, you can dispatch multiple agents simultaneously — one working on each module while you monitor progress from a single dashboard. 

Dispatch these **four agents in parallel**, each as a separate task:

**Agent 1 — Scaffold + Config**
```
Task: "Read AGENTS.md. Create the full project structure 
with empty files. Then build config.py with all Twitter 
queries, LinkedIn queries, pre-filter exclude terms, 
Claude filter prompt, and constants. Also create .env.example 
and requirements.txt with: twscrape twikit playwright 
httpx anthropic gspread google-auth python-dotenv."
```

**Agent 2 — Twitter Collector**
```
Task: "Read AGENTS.md. Build collectors/twitter_collector.py 
exactly as specced — primary using twscrape with cookie auth, 
fallback using twikit. Both return identical List[Dict] output 
format. Include human-paced delays and graceful error handling 
per conventions."
```

**Agent 3 — Intent Filter**
```
Task: "Read AGENTS.md. Build filters/intent_filter.py with 
two functions: pre_filter() for fast string matching against 
PRE_FILTER_EXCLUDE from config, and claude_filter_batch() 
that calls Claude Haiku API with controlled concurrency=3. 
Use httpx async client. Parse JSON from response robustly 
with regex fallback if needed."
```

**Agent 4 — Sheets Writer**
```
Task: "Read AGENTS.md. Build storage/sheets_writer.py using 
gspread with service account auth from .env. Sheet columns: 
Date Found, Source, Company Name, Role Title, Poster Name, 
Poster Type, Poster Profile URL, Post URL, Confidence Score, 
Urgency, Post Text (500 char truncated), Status. 
Append only — never overwrite existing rows. 
Handle duplicate post_id by checking existing sheet data first."