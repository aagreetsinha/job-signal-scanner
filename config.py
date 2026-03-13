from __future__ import annotations

from textwrap import dedent

TWITTER_SEARCH_QUERIES = [
    '"hiring product designer" (india OR bangalore OR bengaluru OR remote OR hybrid OR onsite)',
    '"looking for a product designer" (india OR remote OR hybrid OR onsite)',
    '("senior product designer" OR "mid product designer" OR "product designer") (hiring OR role OR opening) (india OR remote)',
    '("product ux designer" OR "ui ux designer" OR "ux designer") (hiring OR opening) (india OR remote)',
    '("founding designer" OR "first designer") (hiring OR "we are hiring" OR "join our team") (startup OR saas OR remote)',
    '("contract product designer" OR "freelance product designer" OR "product design contract") (remote OR india OR startup)',
    '("join our design team" OR "we are hiring designer" OR "product design role") (startup OR remote OR india)',
    '("need a designer" OR "looking for designer") ("product designer" OR "ux designer") (india OR remote)',
]

TWITTER_FALLBACK_QUERIES = [
    'hiring product designer india',
    'looking for a product designer remote',
    'founding designer hiring startup',
    'senior product designer hiring remote',
    'ui ux designer hiring india',
    'contract product designer remote',
    'product design role remote startup',
]

LINKEDIN_SEARCH_QUERIES = [
    '"hiring product designer" india',
    '"looking for a product designer" remote',
    '"senior product designer" india remote hybrid',
    '"product ux designer" hiring india',
    '"ui ux designer" product startup remote',
    '"contract product designer" remote india',
    '"founding designer" startup hiring',
    '"product design role" india remote hybrid',
]

PRE_FILTER_EXCLUDE = [
    "intern",
    "internship",
    "fresher",
    "junior designer",
    "volunteer",
    "0-1 year",
    "0-2 years",
    "graphic designer",
    "brand designer",
    "visual designer",
    "motion designer",
    "logo design",
    "social media",
    "ux researcher",
    "researcher",
    "part-time",
    "part time",
    "design manager",
    "manager, product design",
    "head of design",
    "director of design",
    "vp design",
    "vice president design",
]

TARGET_ROLE_KEYWORDS = [
    "product designer",
    "mid product designer",
    "staff product designer",
    "senior product designer",
    "principal product designer",
    "lead product designer",
    "founding designer",
    "product design lead",
    "product ux designer",
    "product/ux designer",
    "ui ux designer",
    "ui/ux designer",
    "ux designer",
    "digital product designer",
]

COMPANY_FIT_KEYWORDS = [
    "b2b",
    "saas",
    "startup",
    "developer tools",
    "devtools",
    "fintech",
    "cloud",
    "enterprise",
    "platform",
    "api",
    "workflow",
    "crm",
    "security",
    "observability",
    "analytics",
    "automation",
    "infrastructure",
    "infra",
    "payments",
    "compliance",
    "data",
    "ai platform",
    "artificial intelligence",
    "consumer",
    "b2c",
    "healthtech",
    "edtech",
    "marketplace",
    "ecommerce",
    "e-commerce",
    "ai",
    "agency",
    "studio",
    "series a",
    "series b",
    "series c",
]

LOCATION_KEYWORDS = [
    "india",
    "indian",
    "bangalore",
    "bengaluru",
    "mumbai",
    "delhi",
    "gurgaon",
    "gurugram",
    "hyderabad",
    "pune",
    "chennai",
]

WORK_MODE_KEYWORDS = [
    "remote",
    "hybrid",
    "onsite",
    "in office",
]

HIRING_SIGNAL_KEYWORDS = [
    "hiring",
    "we are hiring",
    "looking for",
    "opening",
    "role",
    "position",
    "join our team",
    "actively hiring",
    "apply",
]

SENIORITY_SIGNAL_KEYWORDS = [
    "senior",
    "staff",
    "lead",
    "principal",
    "founding",
    "first designer",
    "4+ years",
    "5+ years",
    "6+ years",
    "7+ years",
    "3-5 years",
    "4-6 years",
    "experienced",
]

B2B_BUCKET_KEYWORDS = [
    "b2b",
    "saas",
    "enterprise",
    "developer tools",
    "devtools",
    "cloud",
    "infra",
    "platform",
    "api",
    "fintech",
]

B2C_BUCKET_KEYWORDS = [
    "b2c",
    "consumer",
    "marketplace",
    "healthtech",
    "edtech",
    "ecommerce",
    "e-commerce",
    "d2c",
    "gaming",
    "creator",
    "ai app",
    "ai consumer",
    "social",
    "media",
    "travel",
    "health app",
    "wellness",
]

AGENCY_BUCKET_KEYWORDS = [
    "agency",
    "studio",
    "consultancy",
    "consulting firm",
    "design studio",
    "creative agency",
    "digital agency",
]

CONTRACT_BUCKET_KEYWORDS = [
    "contract",
    "contractor",
    "fixed term",
    "fixed-term",
    "6 month",
    "6-month",
    "12 month",
    "12-month",
    "consulting",
    "consultant",
    "freelance",
    "fractional",
]

CLAUDE_FILTER_PROMPT = dedent(
    """
    You are filtering social posts for a job lead scanner.

    Goal:
    Keep only posts that are clearly about hiring for mid-level to senior individual-contributor product design roles.
    Preferred targets are India-based roles first, then global remote roles as fallback.
    Preferred domains are B2B SaaS and technical product companies, but valid fallback domains include consumer,
    fintech, healthtech, edtech, AI products, marketplaces, and agencies/studios.

    Positive signals:
    - Role is product designer, senior product designer, product/UX designer, UI/UX designer, UX designer,
      founding designer, or similar mid-to-senior IC product design role.
    - Role suggests roughly 3-5+ years experience, or clearly mid-level / senior scope.
    - Company sounds like a relevant product company or startup. B2B is preferred but not required.
    - Post suggests current hiring urgency or an active search.
    - India, Bangalore/Bengaluru, hybrid, onsite, and remote contexts are all acceptable.
    - Contract or freelance roles are acceptable if they look substantial, such as 6-12 month engagements.

    Negative signals:
    - Internship, volunteer, junior, fresher, or explicitly entry-level roles.
    - Non-product-design roles like brand, graphic, visual, marketing, research-only, or pure UX research.
    - Clearly manager-only roles such as design manager, head of design, director, or VP unless the post
      still reads like an IC senior product design role.
    - Generic engagement bait, reposts, or posts that mention design hiring but not a specific role/company.

    Return JSON only as an array where each item has:
    {
      "index": <int>,
      "is_design_role": <true|false>,
      "is_senior_appropriate": <true|false>,
      "is_b2b_adjacent": <true|false>,
      "is_match": <true|false>,
      "confidence": <0 to 10 float>,
      "urgency_signal": "high" | "medium" | "low",
      "company_name": <string or null>,
      "role_title": <string or null>,
      "poster_type": "founder" | "hiring_manager" | "hr" | "recruiter" | "unknown",
      "reason": <short string>
    }

    Be conservative. If uncertain, mark is_match=false.
    """
).strip()

OUTPUT_FIELDS = [
    "post_id",
    "date_found",
    "post_created_at",
    "source",
    "company_name",
    "role_title",
    "poster_name",
    "poster_type",
    "poster_profile_url",
    "post_url",
    "confidence_score",
    "urgency",
    "post_text",
    "primary_bucket",
    "engagement_type",
    "work_mode",
    "geo_priority",
    "match_reason",
    "opportunity_key",
    "status",
]

LEGACY_SHEET_COLUMNS = [
    "Date Found",
    "Source",
    "Company Name",
    "Role Title",
    "Poster Name",
    "Poster Type",
    "Poster Profile URL",
    "Post URL",
    "Confidence Score",
    "Urgency",
    "Post Text (500 char truncated)",
    "Primary Bucket",
    "Engagement Type",
    "Work Mode",
    "Geo Priority",
    "Status",
]

SHEET_COLUMNS = [
    *LEGACY_SHEET_COLUMNS,
    "Post Created At",
    "Match Reason",
]

HTTP_TIMEOUT_SECONDS = 45.0
HUMAN_DELAY_MIN_SECONDS = 8.0
HUMAN_DELAY_MAX_SECONDS = 15.0
CLAUDE_CONCURRENCY = 3
CLAUDE_BATCH_SIZE = 8
DEFAULT_MAX_RESULTS_PER_QUERY = 20
MIN_CONFIDENCE_SCORE = 6.0
MIN_HEURISTIC_SCORE = 8
DEFAULT_INTENT_FILTER_PROVIDER = "auto"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-lite"
DEFAULT_ANTHROPIC_MODEL = "claude-3-5-haiku-latest"
MIN_EXPECTED_LINKEDIN_RESULTS = 1
