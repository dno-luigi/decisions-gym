#!/usr/bin/env python3
"""Unknown-term variant: real public documents, cited URLs, zero stored copies.

Fetches each source at run time from its cited URL, hashes the raw bytes with
SHA-256 and records the hash per row, injects one made-up term at 40% of the
text, and extracts two fields per window with exact-match grading. The answer
key is published here and in GYM_UNKNOWN_TERM.md. Roster is the user's pinned
NAMED_EXTRACT order. Output: gym_unknown_term.csv
"""
import csv, hashlib, json, os, time, urllib.request, urllib.error
from datetime import datetime, timezone

from decisions_gym import NAMED_EXTRACT, grade, post

UT_TERM = "qexdril"
UT_SENTENCE = ('For purposes of this section, the parties shall comply with the '
               '"qexdril" protocol, which means the quarterly reconciliation of billed '
               'line items against the ledger of record.')
UT_FIELDS = {
    "unknown_term": {"type": "text",
                     "instructions": "Find the unfamiliar term set off in quotes that the parties must comply with"},
    "protocol_definition": {"type": "text",
                            "instructions": "Find what the quoted protocol is defined to mean"},
}
UT_TRUTH = {"unknown_term": "qexdril",
            "protocol_definition": "quarterly reconciliation of billed line items against the ledger of record"}
UT_SOURCES = [
    {"kind": "court_filing",
     "url": "https://www.govinfo.gov/content/pkg/USCOURTS-ca4-14-02391/pdf/USCOURTS-ca4-14-02391-0.pdf"},
    {"kind": "sec_exhibit",
     "url": "https://www.sec.gov/Archives/edgar/data/93410/000009341024000007/ex101psusharesettled.htm"},
    {"kind": "rfp",
     "url": "https://dhcd.dc.gov/sites/default/files/dc/sites/dhcd/publication/attachments/2026%20Consolidated%20Request%20for%20Proposals%20(RFP).pdf"},
    {"kind": "code",
     "url": "https://raw.githubusercontent.com/psf/requests/main/src/requests/sessions.py"},
    {"kind": "code_assistant",
     "url": "https://raw.githubusercontent.com/django/django/main/django/db/models/query.py"},
]
UT_WINDOWS = [500, 1000, 0]  # 0 = full document
UT_CSV_FIELDS = ["timestamp", "model", "source_kind", "source_url", "source_sha256",
                 "window_chars", "fields_total", "fields_hit", "extracted",
                 "cost", "latency_s", "truncated", "passes", "status", "error"]


def ut_fetch(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "decisions-gym research (contact: dnoluigi@gmail.com)"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def ut_text(kind, data):
    import io, re
    if kind in ("court_filing", "rfp"):
        import pypdf
        r = pypdf.PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in r.pages)
    s = data.decode("utf-8", "replace")
    if kind == "sec_exhibit":
        s = re.sub(r"<[^>]+>", " ", s)
    return s


def ut_run(key):
    rows = []
    for src in UT_SOURCES:
        sha, err0, text = "", "", None
        try:
            data = ut_fetch(src["url"])
            sha = hashlib.sha256(data).hexdigest()
            text = ut_text(src["kind"], data)
        except Exception as e:
            err0 = ("fetch: " + type(e).__name__ + " " + str(e))[:300]
        if text is None or UT_TERM in text:
            for model in NAMED_EXTRACT:
                rows.append({
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    "model": model, "source_kind": src["kind"], "source_url": src["url"],
                    "source_sha256": sha, "window_chars": "", "fields_total": 0,
                    "fields_hit": 0, "extracted": "", "cost": "", "latency_s": "",
                    "truncated": "", "passes": "", "status": -1,
                    "error": err0 or ("term collision: source already contains " + UT_TERM)})
            print("ut skip", src["kind"], err0 or "collision", flush=True)
            continue
        off = max(1, int(len(text) * 0.4))
        doc = text[:off] + " " + UT_SENTENCE + " " + text[off:]
        for wnd in UT_WINDOWS:
            state = doc if wnd == 0 else doc[max(0, off - wnd): off + wnd]
            for model in NAMED_EXTRACT:
                row = {
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    "model": model, "source_kind": src["kind"], "source_url": src["url"],
                    "source_sha256": sha, "window_chars": ("full" if wnd == 0 else wnd),
                    "fields_total": 0, "fields_hit": 0, "extracted": "",
                    "cost": "", "latency_s": "", "truncated": "", "passes": "",
                    "status": "", "error": ""}
                data_, status, latency, err = post(
                    "https://openrouter.ai/api/alpha/extractions",
                    {"model": model, "state": state, "fields": UT_FIELDS}, key)
                row["status"] = status
                row["latency_s"] = latency
                row["error"] = err
                if isinstance(data_, dict):
                    usage = data_.get("usage") or {}
                    row["cost"] = usage.get("cost", "")
                    row["truncated"] = usage.get("truncated", "")
                    row["passes"] = usage.get("passes", "")
                    resp = None
                    for k in ("fields", "results", "answers", "extractions", "output"):
                        if isinstance(data_.get(k), dict):
                            resp = data_[k]
                            break
                    got = {}
                    if resp:
                        for name, spec in resp.items():
                            got[name] = (spec.get("value", spec.get("guess", spec.get("text", "")))
                                         if isinstance(spec, dict) else spec)
                    row["extracted"] = json.dumps(got)[:400]
                    total, hit = grade(got, UT_TRUTH)
                    row["fields_total"] = total
                    row["fields_hit"] = hit
                rows.append(row)
                print("ut", src["kind"], row["window_chars"], model,
                      str(row["fields_hit"]) + "/" + str(row["fields_total"]), flush=True)
                time.sleep(0.6)
    with open("gym_unknown_term.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=UT_CSV_FIELDS)
        w.writeheader()
        for row in rows:
            w.writerow(row)
    print("wrote " + str(len(rows)) + " unknown-term rows", flush=True)


def main():
    ut_run(os.environ.get("OPENROUTER_API_KEY", ""))


if __name__ == "__main__":
    main()
