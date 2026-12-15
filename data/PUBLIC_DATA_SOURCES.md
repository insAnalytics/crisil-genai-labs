# Public data sources for the five use cases

The course data in `data/` is fictional: Aranya Steel & Power, its subsidiaries, Nirmaan Highways and Sudhan
Housing Finance. Every document type the client named has a fictional example there, so each demo runs on day one.
For the capstone, teams can add **real public documents** using the sources below. Everything here is public. No
Crisil-internal, client or confidential data goes into the lab tenant.

| Use case | Fictional example already in `data/` | Real public source (this guide) | Helper in `tools/public_data/` |
| --- | --- | --- | --- |
| 1 Credit Rating Intelligence Assistant | annual report, Q2 results, earnings call transcript, investor presentation, rating rationales, committee note | NSE, BSE, company IR pages, rating agency rationales | none (manual download) |
| 2 Financial Document Intelligence | annual reports (statements, notes, MD&A, risk factors), quarterly results, investor presentation, sustainability/ESG report | NSE, BSE, IR pages, BRSR/ESG reports, SEC EDGAR | `fetch_sec_edgar.py` |
| 3 Corporate Relationship Knowledge Graph | `data/graph/reference_graph.json` (companies, subsidiaries, promoter, lenders, directors, guarantees) | annual reports, exchange filings, rating reports, Wikidata, MCA | `fetch_wikidata_companies.py` |
| 4 Corporate Monitoring & Early Warning Agent | `data/feeds/announcements.jsonl` (exchange filings, news, press releases, a SEBI order, RBI circulars) | NSE, BSE, SEBI, RBI, company press releases | `fetch_regulator_feeds.py` |
| 5 Research & Sector Intelligence Assistant | `sector_outlook_2027`, `rbi_style_fsr_extract_dec2026` (an RBI-style extract with invented figures) | RBI publications, sector and economic reports | `fetch_regulator_feeds.py --feeds rbi-publications` (to find new publications) |

## Rules for every source (read first)

- **Public data only.** Never put Crisil-internal, client or confidential documents in the lab, even "just to test".
- **NSE and BSE: download by hand.** Their website terms do not allow automated scraping, crawling or bulk
  downloading, and both sites block it. Use the browser, a few documents at a time. There is deliberately no NSE/BSE
  scraper in this repository. For volume, Crisil would use a licensed data feed.
- **Respect robots.txt and rate limits** on every site. One request at a time, with pauses. The helpers do this.
- **Identify yourself.** SEC EDGAR requires a User-Agent with a contact e-mail (`SEC_USER_AGENT`); Wikidata asks
  for a descriptive User-Agent (`WIKIDATA_CONTACT` adds your team's contact). Never put a personal e-mail in code.
- **Copyright.** Rating rationales, research reports and annual reports are copyrighted. Use them for training and
  analysis inside the course; do not republish them or commit them to git. `data/public/` is git-ignored for this
  reason, and so is `data/feeds/public_announcements.jsonl`.
- **Personal data.** Directors' names and roles are public, but collect no more than you need (no addresses, PAN,
  phone numbers). Module 6's PII masking applies to real documents too.
- **Cite and date everything.** Keep the URL and publication date in the catalogue entry, so every answer can be
  traced back to its source.

## How real data goes into the pipeline

### Documents (use cases 1, 2 and 5): `data/docs` + catalogue, then `uv run demo 3.1`

1. Save the PDF (or `.txt` / `.md`) in `data/docs/`. Use a short lower-case name with underscores; it becomes the
   document id in citations, e.g. `tata_steel_annual_report_fy26.pdf` is cited as `[tata_steel_annual_report_fy26 p.12]`.
2. Add an entry to `data/docs/catalog.json`:

   ```json
   "tata_steel_annual_report_fy26": {
     "title": "Tata Steel - Integrated Report and Annual Accounts FY2026",
     "company": "Tata Steel Limited",
     "doc_type": "annual_report",
     "date": "2026-06-30",
     "sector": "steel",
     "allowed_roles": ["analyst", "rating_committee"],
     "default_index": true,
     "source_url": "https://www.nseindia.com/companies-listing/corporate-filings-annual-reports"
   }
   ```
   Use the `doc_type` values already in the catalogue: `annual_report`, `quarterly_results`,
   `earnings_call_transcript`, `investor_presentation`, `sustainability_report`, `rating_rationale`,
   `sector_report`, `regulator_publication`, `press_release`. Extra keys such as `source_url` are kept and ignored by the code.
3. Run `uv run demo 3.1`. Only new or changed files are embedded (the manifest records each file's hash).
4. Ask: `uv run demo 3.3 --question "..."` or `uv run demo 3.3 --chat`.
5. Write golden questions for the new documents in `data/golden/golden_qa.jsonl` (next free id; `sources` as
   `docname#page`) and run `uv run demo 5.1`. Without golden questions you cannot tell whether the answers are right.

Practical notes:
- Real annual reports have 200 to 400 pages, which means hundreds of chunks. Embedding is cheap, but retrieval gets
  harder. Start with the sections your use case needs (MD&A, notes on borrowings, related parties, risk factors),
  or keep the whole report and compare both with the golden set.
- Scanned PDFs have no text layer: pdfplumber returns nothing. Parse them with Docling and OCR
  (`uv run demo 3.8 --file <name>.pdf --ocr`), or Azure AI Document Intelligence on Crisil's tenant.
- `get_financials` and `compute_credit_ratios` (Module 4) read the hand-checked figures in
  `data/structured/financials.json`. To use them for a real company, type its figures in from the annual report and
  check them; the model must never be the source of those numbers.
- The fictional golden set (Q01 to Q22) refers to the fictional documents. Keep them in the index while you build,
  or set `"default_index": false` on them and write your own golden set.

### Feeds (use case 4): the `announcements.jsonl` format, then `uv run demo 4.6 --feed ...`

One JSON object per line, the same fields as `data/feeds/announcements.jsonl`:

```json
{"id": "BSE-20261210-001", "date": "2026-12-10", "company": "Tata Steel Limited", "source": "exchange_filing",
 "headline": "Outcome of board meeting", "text": "Two or three sentences copied from the filing.",
 "url": "https://www.bseindia.com/..."}
```

- `source` is one of `exchange_filing`, `press_release`, `news`, `regulator` (a circular or notification) or
  `regulator_order` (an enforcement order on a company you monitor: demo 4.6 always escalates these).
- Optional `"scope": "market"` marks an item that names no borrower you monitor (most RBI and SEBI items). Demo 4.6
  classifies and logs it but skips the graph lookup, the source rule and the cumulative points.
- `id` must be unique: demo 4.6 remembers which ids it has processed (`runs/ewa_state.json`).
- For "also affects" to work, the company must be in the graph (see use case 3).

Run it: `uv run demo 4.6 --feed data/feeds/public_announcements.jsonl` (add `--reset` to process everything again).
Each new item is one model call.

### Graph (use case 3): graph JSON, merge, Neo4j

Our graph format is `data/graph/reference_graph.json`: `nodes` (`id`, `type`: Company / Person / Lender, attributes)
and `edges` (`source`, `target`, `relation`, `detail`, `evidence`). Relations: `HOLDS_STAKE_IN`, `GUARANTEES`,
`LENDS_TO`, `DIRECTOR_OF` (Lab 3b shows how to add more).

- From documents: `uv run demo 3.4` extracts the graph from everything in `data/docs` into `indexes/graph.json`
  (it overwrites that file).
- From Wikidata: `fetch_wikidata_companies.py` (below) writes a graph JSON and a `.cypher` file, and can merge
  into `indexes/graph.json` (it writes a `.bak` first). Run it **after** demo 3.4, because 3.4 overwrites the file.
- Then: `uv run demo 3.10 --company "<company>" --defaulter "<a subsidiary>"` (Neo4j if `NEO4J_URI` is set,
  otherwise networkx), `uv run demo 3.5 --question "..."` (GraphRAG), demo 4.6 (exposure of related companies).
- Neo4j by hand: paste the `.cypher` file into Neo4j Browser (Aura Free, Desktop or Docker).
- Demo 5.3 scores an extracted graph against `reference_graph.json`. For a real company, build a small reference
  graph by hand from the annual report and MCA data, and score against that.

---

## Use case 1 · Credit Rating Intelligence Assistant

Capabilities: answer rating-analyst questions with page citations; track rating drivers and sensitivity factors
across a company's filings, calls and rationales. Modules: Docling, GraphRAG, Neo4j, LlamaIndex, Microsoft Agent
Framework (MAF), RAGAS.

| Source | URL | What to download |
| --- | --- | --- |
| NSE Corporate Filings | https://www.nseindia.com/companies-listing/corporate-filings | Annual reports, financial results, investor presentations, earnings call transcripts, credit rating disclosures |
| BSE Corporate Announcements | https://www.bseindia.com/corporates/ann.html | The same filings as PDF attachments, searchable by company, category and date |
| Company investor relations pages | the company's website, "Investors" section | Annual reports, presentations, call transcripts and recordings |
| CRISIL Ratings | https://www.crisilratings.com | Published rating rationales (search by company) |
| ICRA | https://www.icra.in | Rating rationales |
| CARE Ratings | https://www.careratings.com | Rating rationales / press releases |
| India Ratings & Research | https://www.indiaratings.co.in | Rating rationales |

Manual download steps:
- **NSE**: open the corporate filings page, choose the filing type (for example *Announcements*, *Annual Reports*,
  *Financial Results*), type the company name or symbol, set the period, and open the attachment (PDF) of each
  filing you need. Save it with a clear name in `data/docs/`.
- **BSE**: on Corporate Announcements, choose the company in *Security Name*, pick a category (for example
  *Result*, *Board Meeting*, *Company Update*) and the date range, and download the PDF in each row.
  Earnings call transcripts and investor presentations are usually filed under *Company Update*; listed companies
  must file call transcripts with the exchanges.
- **Rating rationales**: search the company on each agency's site and save the rationale PDF (or the page as PDF).
  Two or three rationales for the same company from different agencies make a good multi-document test.

Rerun: `uv run demo 3.1`, `3.3`, `3.5`/`3.10` (group exposure), `3.6` (multi-document), `3.9` (LlamaIndex),
`4.4` and `4.7` (credit memo with approval), `5.1` and `5.5` (RAGAS) with your golden questions.

## Use case 2 · Financial Document Intelligence

Capabilities: statement extraction, ratio calculation (in code), risk factors, MD&A summaries, multi-document and
multi-year comparison. Modules: Docling (parsing), structured output with validators (Module 2), RAG (Module 3),
evaluation (Module 5).

| Source | URL | What to download |
| --- | --- | --- |
| Annual reports, quarterly results, investor presentations | NSE and BSE (above), company IR pages | Statements, notes, MD&A, risk factors, segment data |
| Sustainability / ESG reports | Company IR pages; Business Responsibility and Sustainability Reports (BRSR) filed with NSE/BSE | Emissions, water, safety, governance data |
| SEC EDGAR (global examples) | https://www.sec.gov/edgar | 10-K (annual), 10-Q (quarterly), 20-F (foreign issuers) |

SEC EDGAR helper (official endpoints only: `company_tickers.json`, the submissions API, the Archives URL):

```bash
export SEC_USER_AGENT="Your Team Name your.email@yourcompany.com"     # required by the SEC; the script refuses without it
python tools/public_data/fetch_sec_edgar.py --ticker MSFT --sections   # latest 10-K: .htm, .json, _sections.txt
python tools/public_data/fetch_sec_edgar.py --ticker MSFT --form 10-Q --sections
```
On Windows PowerShell: `$env:SEC_USER_AGENT = "Your Team Name your.email@yourcompany.com"`.
Files go to `data/public/edgar/` (git-ignored). `--sections` keeps Item 1A (Risk Factors) and Item 7 (MD&A) as
plain text with a `---page---` between them; copy that `.txt` into `data/docs/`, add a catalogue entry
(`doc_type`: `annual_report`) and run `uv run demo 3.1`. Page citations then refer to those two sections.
The SEC allows at most 10 requests per second; the script makes three, half a second apart.

Rerun: `uv run demo 3.8 --file <name>.pdf` (Docling vs pdfplumber on a real report), `2.2` and `2.6` (structured
extraction with validators: change the `TARGETS` list at the top of the file to your documents), `3.1`, `3.3`,
`3.6`, `5.1`.

## Use case 3 · Corporate Relationship Knowledge Graph

Capabilities: companies, subsidiaries, promoters, sectors, instruments, directors and ratings as a graph; exposure
and shared-director queries with evidence. Modules: GraphRAG (3.5, Microsoft GraphRAG 3.11), Neo4j (3.10), graph
evaluation (5.3).

| Source | URL | What to take |
| --- | --- | --- |
| Annual reports | NSE, BSE, IR pages | Subsidiaries and associates (Form AOC-1), related parties, guarantees, board of directors, shareholding |
| Exchange filings | NSE, BSE | Shareholding pattern (promoter holding, pledges), board changes |
| Rating reports | rating agency sites (use case 1) | Rated instruments, group support, rating and outlook |
| Wikidata | https://www.wikidata.org | Parent, owners, subsidiaries, industry, country, key people, ISIN, LEI, ticker |
| MCA public disclosures | https://www.mca.gov.in | CIN (company identification number), registered details, current directors with DIN |

Wikidata helper (SPARQL against https://query.wikidata.org/sparql):

```bash
python tools/public_data/fetch_wikidata_companies.py --name "Tata Steel"
python tools/public_data/fetch_wikidata_companies.py --qid Q963101 --merge-into indexes/graph.json
uv run demo 3.10 --company "Tata Steel" --defaulter "Tata Steel UK"
```
Output: `data/public/wikidata/<name>.json` (our graph format) and `<name>.cypher` (Neo4j). Chairpersons and board
members become `DIRECTOR_OF`; a chief executive becomes `EXECUTIVE_OF` (an extra relation type); industry, country,
exchange and ticker, ISIN and LEI are stored on the company node. Wikidata is crowd-sourced: it is good for structure
and identifiers but can be incomplete or out of date (a "parent" may be a business group rather than a legal
entity). Check against the annual report before using an edge in credit work. Set `WIKIDATA_CONTACT` to put your
team's contact in the User-Agent.

MCA (manual): on https://www.mca.gov.in use *MCA Services > Master Data > View Company or LLP Master Data*
(search by name or CIN; a captcha is required, so this is manual) for the CIN, status and directors. Add the CIN as
a node attribute (`"cin": "L27100..."`): it is the natural key for entity resolution, better than names.

Rerun: `uv run demo 3.4` (extract from your documents), the Wikidata helper with `--merge-into`, `3.10`, `3.5`,
`3.11`, and `5.3` against a small hand-built reference graph.

## Use case 4 · Corporate Monitoring & Early Warning Agent

Capabilities: event detection, risk monitoring, news and filing analysis, alerts and escalation with
acknowledgement. Modules: Microsoft Agent Framework (4.6, 4.8 orchestration), governance (Module 6 policy and
audit), observability (Module 7 traces and cost).

| Source | URL | What to take |
| --- | --- | --- |
| NSE announcements | https://www.nseindia.com/companies-listing/corporate-filings | Announcements of the companies you monitor (manual) |
| BSE announcements | https://www.bseindia.com/corporates/ann.html | Same, by company, category and date (manual) |
| SEBI circulars and orders | https://www.sebi.gov.in | RSS: https://www.sebi.gov.in/sebirss.xml (press releases, circulars, orders) |
| RBI notifications | https://www.rbi.org.in | RSS: https://rbi.org.in/notifications_rss.xml, https://rbi.org.in/pressreleases_rss.xml |
| Corporate press releases | company IR / media pages | Press releases of the companies you monitor (manual) |

RBI and SEBI helper (official RSS feeds, listed on https://www.rbi.org.in/Scripts/rss.aspx and
https://www.sebi.gov.in/rss.html):

```bash
python tools/public_data/fetch_regulator_feeds.py --limit 5                       # RBI notifications + SEBI, newest 5 each
python tools/public_data/fetch_regulator_feeds.py --feeds rbi-notifications --grep "housing finance"
python tools/public_data/fetch_regulator_feeds.py --feeds sebi --kinds order --watch "Tata Steel"
uv run demo 4.6 --feed data/feeds/public_announcements.jsonl
```
Items get `"scope": "market"` unless a `--watch` name appears in them; then the item is tagged with that company,
and a SEBI order becomes `regulator_order` (always escalated). `--append` adds new items to the file instead of
replacing it, so you can run it daily. For NSE/BSE, copy the filings of your watch-list companies into the same
file by hand (format above).

Rerun: `uv run demo 4.6 --feed ...` (then `--ack <alert_id>`), `4.8 --company "<company>"`, `6.3` (policy and audit
of the agent's tools), `7.1` (cost per feature, tag `early-warning`).

## Use case 5 · Research & Sector Intelligence Assistant

Capabilities: sector outlook, economic trends, research summaries and cross-report synthesis with citations.
Modules: agentic RAG and context budget (3.6), LlamaIndex (3.9), evaluation (5.1).

| Source | URL | What to download |
| --- | --- | --- |
| RBI publications | https://www.rbi.org.in (Publications; RSS https://rbi.org.in/Publication_rss.xml) | Financial Stability Report (twice a year), Monetary Policy Statement and Report, RBI Bulletin, Annual Report, sectoral deployment of bank credit (data release) |
| RBI data | https://data.rbi.org.in (Database on Indian Economy) | Time series: bank credit by sector, rates |
| Sector and economic reports | Ministry and industry body publications (for example Ministry of Steel, Ministry of Road Transport and Highways, National Housing Bank), rating agencies' public sector outlooks | Sector outlooks, statistics |

Steps: download the PDF from the publication page, save it in `data/docs/` with `doc_type`
`regulator_publication` or `sector_report` and `sector` `multi`, run `uv run demo 3.1`, then
`uv run demo 3.6 --question "..."` for cross-report questions. The fictional `rbi_style_fsr_extract_dec2026` shows
the kind of content (rates, bank credit to steel, infrastructure and HFCs, stress tests); its figures are invented
and must never be quoted as RBI data.

Rerun: `3.1`, `3.6`, `3.9 --question "..."`, `3.3 --chat`, `5.1` with your golden questions.

---

## Helper scripts at a glance

| Script | Endpoint | Needs | Writes |
| --- | --- | --- | --- |
| `fetch_regulator_feeds.py` | RBI and SEBI RSS feeds | nothing | `data/feeds/public_announcements.jsonl` |
| `fetch_wikidata_companies.py` | https://query.wikidata.org/sparql | optional `WIKIDATA_CONTACT` | `data/public/wikidata/<name>.json` and `.cypher`; optional merge into `indexes/graph.json` |
| `fetch_sec_edgar.py` | `www.sec.gov` / `data.sec.gov` | `SEC_USER_AGENT` (name and e-mail) | `data/public/edgar/` |

All three are plain Python (`requests`), run from the `crisil-genai-labs` folder (`python tools/public_data/<script> --help`),
and make only a few requests per run. They do not call any model.
