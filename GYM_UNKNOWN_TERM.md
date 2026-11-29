# Unknown-Term Window Variant

Run gate: nothing fires without the user's explicit word. A push to main runs this
variant (workflow default backend = unknown_term); cost is pennies (scaledown) plus
free-tier calls.

## Design
Real public documents are fetched at run time from their cited URLs; nothing is
committed. Each document's raw bytes are hashed (SHA-256) and recorded with each
row, so anyone can re-fetch the same URL and verify the exact text the model saw.
If a re-fetch no longer matches the hash, the run flags it rather than grading
silently.

One synthetic element keeps the answer key exact: the script injects a made-up term
into each document at 40% of its length. The injected sentence is published here, so
the answer key is code-published and the base material is entirely real.

Injected sentence:

    For purposes of this section, the parties shall comply with the "qexdril"
    protocol, which means the quarterly reconciliation of billed line items against
    the ledger of record.

Fields (extraction endpoint, exact-match grading):

    unknown_term        -> qexdril
    protocol_definition -> quarterly reconciliation of billed line items against the ledger of record

Windows tested around the injection point: 500 chars, 1000 chars, full document.
Roster: NAMED_EXTRACT, the user's pinned order: scaledown/extract first, then
perplexity/pplx-decider-v1.3:free and perplexity/pplx-decider-flash-v1.3:free.
Separation of concerns: the user prepares none of the material; the answer key is
the injected strings, graded by code.

## Sources (fetched 2026-11-28, hashes of the exact bytes downloaded)

| kind | url | sha256 | bytes | chars |
|---|---|---|---|---|
| court_filing | https://www.govinfo.gov/content/pkg/USCOURTS-ca4-14-02391/pdf/USCOURTS-ca4-14-02391-0.pdf | aa97382cd1dd979beefc72f8dc7e4200243ad91164884ae2bb986899b6b42da9 | 180357 | 31302 |
| sec_exhibit | https://www.sec.gov/Archives/edgar/data/93410/000009341024000007/ex101psusharesettled.htm | b6ab2d187849a6c6ddf2903cc60946dbd547e995eb32a631da3bafdd25d1b8af | 13759 | 12604 |
| rfp | https://dhcd.dc.gov/sites/default/files/dc/sites/dhcd/publication/attachments/2026%20Consolidated%20Request%20for%20Proposals%20(RFP).pdf | c22392403eb191c242bc6adf199c02330a17bfb3a33cf32899c453f102dddf0a | 2528625 | 277015 |
| code | https://raw.githubusercontent.com/psf/requests/main/src/requests/sessions.py | 3d2089736ced93b2b405624a943f866d22652b17df06a85eb010f86272fc3e7d | 34072 | 34072 |
| code_assistant | https://raw.githubusercontent.com/django/django/main/django/db/models/query.py | bb2f60976270129c8f9630fd110271091ec1d273fc8d5634ed159321607551d3 | 122274 | 122274 |

Preflight (no model calls): every source fetched live, parsed, term verified absent,
injection verified single, term and definition verified inside the +-500 window.

## Output

gym_results.csv, the same results file the main sweeps write. Variant rows keep
the standard columns: schema_flavor carries ut:<source_kind>, position carries
full or win<chars>@inject40%, and the extracted JSON cell carries the cited
source URL and the SHA-256 of the fetched bytes next to the model's fields.
The variant runs inside decisions_gym.py (backend unknown_term).
