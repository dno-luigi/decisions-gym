# decisions-gym

A controlled test harness for document-extraction models. Every run fetches real public documents, sends them through a fixed roster of models over OpenRouter, grades what comes back, and commits the results. Same protocol every run, public sources, every row in the open.

## The question

Can cheap, large-context extraction models do the field-level document review professionals pay humans for? Given a real contract, claim form, purchase agreement, or lease, can a fixed roster return named fields (parties, dates, amounts, clauses) reliably, at a cost near zero?

## The protocol

Every run follows the same steps:

1. **Gate.** Nothing fires without the user's explicit word. A push runs the workflow's default backend; naming a backend runs that test.
2. **Fetch.** Sources are public documents pulled at run time from their cited URLs: SEC EDGAR exhibits, CMS.gov manuals, state government sample forms. Nothing is copied into the repo. Each document's raw bytes are hashed (SHA-256) in the run log, so a re-fetch can be checked against the exact bytes the model saw.
3. **Text.** HTML is stripped to plain text; PDFs go through pdftotext. Character and token counts are recorded per row.
4. **Order.** scaledown/extract runs first; the free-tier decider pair runs after it, in parallel. Same order every run so results stay comparable.
5. **Grade.** A field counts as a hit when the model returned a non-empty value for it. fields_hit / fields_total goes in the row.
6. **Record.** One row per model per source per run, appended to gym_results.csv and committed.

decisions_gym.py holds the harness (fetch, hash, post, grade, write). .github/workflows/gym.yml holds the experiments: one Python block per backend.

## The roster, and why it is pinned

| Model | Role | Status |
|---|---|---|
| scaledown/extract (Classified) | extraction, runs first | active |
| perplexity/pplx-decider-v1.3:free | free decider pair | active |
| perplexity/pplx-decider-flash-v1.3:free | free decider pair | active |
| lingdt | former candidate | dropped: 33K context is not nearly enough |
| pplx-decider-v1.2 / -flash-v1.2 | former pair | dropped: 0% on every row |

The roster is pinned to named models on purpose. There are no catalog sweeps; MODELS=discover is the only path that lists the catalog. The workflow's experiment blocks hard-code the active roster; the NAMED_* constants in decisions_gym.py still name the retired v1.2 pair and are superseded by the workflow.

## Schema constraints

Learned from the API's actual behavior, and holding for every test:

- Every extraction property is a string or an array of strings. The API returns HTTP 400 for date or number types.
- Entity description fields are full instructional phrases ("Find the purchase price exactly as written, including the written-out words that accompany the figure"), never bare labels.
- Scaledown entity definitions are nested under provider.options.scaledown.entities, never a top-level extra_body key.
- The scaledown relevance threshold is 0.3, set during the legal tuning pass.

## Phase 1: the synthetic sweep

Before real documents, the harness ran synthetic contract and claim variants through the roster across token windows (backend or-extract), to find each model's floor and ceiling cheaply.

Aggregate: scaledown/extract 86% (1029/1200), pplx-decider-flash-v1.3:free 76% (517/678), pplx-decider-v1.3:free 71% (484/678). lingdt and the v1.2 pair scored 0%, which is what retired them. Rows live in gym_results.csv under backend or-extract; earlier-phase rows are archived in gym_results_archive.csv.

## Phase 2: real-document categories

Each category asks the same question of a different profession's paperwork: named fields per document, same protocol, same grading.

### Category 1: legal

Source: the PSU share settlement exhibit on SEC EDGAR, about 2,900 tokens, one document, seven runs overnight Nov 28-29.

Fields: contracting parties, effective date, termination clause, governing law, liability cap (extraction), plus liability risk assessment (classification).

Results as recorded: scaledown 0/35 (0%), pplx-decider-v1.3:free 7/35 (20%), flash-v1.3:free 7/35 (20%). The classification pass (backend or-decisions, six rows) returned high-confidence labels on every row (0.996 to 0.999) but recorded 0/6 under the hit rule; the mapping between the label it returns and the graded answer shape is unresolved.

Timeline that matters: these rows were collected with the original field instructions, before the tuning pass. The tuned configuration is what the task1 rows captured. The category has not been re-run with tuned instructions; that re-run should happen before any conclusion about extraction on legal documents.

### The tuning bench (task1)

Same document, tuned configuration: four null-field instructions rewritten as full instructional phrases and the scaledown threshold set to 0.3. scaledown moved from 1/5 to 3/5, and the flash classification pass hit 2/2 (liability_risk_assessment = low_risk on both rows). The schema constraints section above is what this pass produced. The 40% aggregate covers both configurations; read the two rows, not the average.

### Category 2: medical billing

Sources: Medicare Claims Processing Manual chapter 1 (CMS.gov PDF) and a Texas Attorney General sample CMS-1500 claim form (PDF), about 3,500 tokens each.

Fields: on the claim form, form title, form number, OMB number, payer options, approval line; on the manual chapter, document title, chapter number, revision number, section headings, non-covered section.

Results: scaledown 10/10 (100%), pplx-decider-v1.3:free 9/10 (90%), flash-v1.3:free 5/10 (50%). The paid extractor filled every field on both documents at $0.00014 per document. The decider split ran the opposite way from CRE: here the careful decider clearly beat the flash one.

### Category 3: CRE due diligence

Sources: a REIT purchase-and-sale agreement on SEC EDGAR (Generation Income Properties; a $7.25M real-estate deal, about 23K tokens) and an office lease exhibit (99 Coolidge Avenue, Watertown MA; 72,846 rentable square feet, about 52K tokens).

Fields: on the PSA, contracting parties, purchase price, earnest money, due diligence period, property description; on the lease, landlord, tenant, premises description, lease term, base rent.

Results: scaledown 7/10 (70%), pplx-decider-v1.3:free 8/10 (80%), flash-v1.3:free 8/10 (80%). Detail worth reading: the free decider pulled the lease 5/5 clean; flash left the tenant name empty on that same lease; scaledown lost two on it. All six rows returned 200s. Total cost: about $0.003.

## Results so far

| Test | scaledown/extract | pplx-decider-v1.3:free | pplx-decider-flash-v1.3:free |
|---|---|---|---|
| or-extract (synthetic sweep) | 86% (1029/1200) | 71% (484/678) | 76% (517/678) |
| legal (category, pre-tuning) | 0% (0/35) | 20% (7/35) | 20% (7/35) |
| task1 (tuning bench) | 40% (4/10) | not run | 2/2 classification |
| medical (category) | 100% (10/10) | 90% (9/10) | 50% (5/10) |
| cre (category) | 70% (7/10) | 80% (8/10) | 80% (8/10) |

No single winner. The paid extractor was cleanest on medical billing; the free decider won the longest document outright. That is the finding so far: document type changes the ranking, so category coverage buys more confidence than more rows in one category.

## What "hit" means, and what it does not

A hit is a non-empty value. No run has been graded against a gold-standard answer key yet, so these percentages measure filled, not correct. Until answer keys exist, treat every percentage above as an upper bound. Building the keys per category is the next piece of work.

## Limitations

- Two documents per category, one document in legal. These runs establish feasibility and sensitivity, not quotable rates.
- One extraction threshold (0.3), tuned on one task, reused everywhere. It has not been swept.
- The legal category rows predate the tuned instructions; the category needs a re-run before conclusions.
- The classification pass's label-to-hit-rule mapping is unresolved (0/6 recorded against non-empty, high-confidence labels).
- Three rows in gym_results.csv are git merge-conflict artifacts, not measurements. They are excluded from every number above.
- Free-tier deciders carry rate limits and variable latency (0.1s to 9.3s observed).

## Next

- Category 4: insurance claims adjusting (claims adjusters), same protocol.
- Gold-standard answer keys per category, so grading moves from filled to correct.
- Re-run the legal category with the tuned instructions.
- Consider recording each source's SHA-256 in the CSV itself; it currently lives in the run log, so verification depends on reading run logs.

## Repo map

- decisions_gym.py — the harness: fetch, hash, token measure, post, grade, write.
- .github/workflows/gym.yml — the experiments, one Python block per backend.
- main_dg.py — the earlier v3 harness, kept for the record.
- ut_variant.py, GYM_UNKNOWN_TERM.md, gym_unknown_term.csv — the unknown-term window variant (real public documents, cited, zero copies, hash verification in the CSV), documented separately.
- gym_results.csv — every recorded row. gym_results_archive.csv — archived phase-1 rows.
- benchmarks/ — held documents and analysis scripts.

## Reproducing

Every source is a public URL recorded in the workflow blocks. Fetch it, hash it, compare against the run log, and you have the exact bytes the models saw. A full category run costs pennies (scaledown) plus free-tier calls.
