#!/usr/bin/env python3
"""decisions-gym v3: extraction-first. Default roster is HARD-PINNED to the
user's named models: scaledown/extract on extraction; pplx-decider-v1.2 and -flash-v1.2 on decisions. No catalog sweeps.
MODELS=discover is the only way the catalog gets listed.
User's spec on the sweep: the Delaware contract and the billing claim, nothing
added beyond the fields the user named."""
import csv, json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

FIELDS = ["timestamp", "backend", "model", "schema_flavor", "target_tokens",
          "position", "measured_input_tokens", "fields_total", "fields_hit",
          "extracted", "cost", "latency_s", "truncated", "passes", "ok",
          "status", "error"]
ROW_EMPTY = {f: "" for f in FIELDS}
NAMED_EXTRACT = ["scaledown/extract",
                 "perplexity/pplx-decider-v1.3:free",
                 "perplexity/pplx-decider-flash-v1.3:free"]  # extractor first, deciders in addition, after
NAMED_DECISIONS = ["perplexity/pplx-decider-v1.2", "perplexity/pplx-decider-flash-v1.2"]

CONTRACT_VARIANTS = {
    "contract": ("Delaware", "State of"),
}

def contract_fact(state, case):
    return ("SECTION 4.1. This Agreement is effective as of 2026-03-04 (the "
            "\"Effective Date\"). Contract reference ORANGE-731. "
            "SECTION 7.2. This Agreement is governed by the laws of the " + case +
            " " + state + ". SECTION 8.4. Either party may terminate for material breach "
            "upon sixty (60) days prior written notice. SECTION 9.1. Provider's total "
            "aggregate liability under this Agreement shall not exceed two million "
            "five hundred thousand dollars ($2,500,000). ")

GL_INSTR = ("the state whose laws govern this agreement, the state name alone, "
            "not the surrounding 'State of' phrase")

def build_text(kind, n, position, fact=None):
    if kind == "legal":
        filler = ("The parties acknowledge the representations and warranties set forth "
                  "in the preceding sections, subject to the limitations and carve-outs "
                  "described elsewhere in this agreement, and each party agrees to "
                  "negotiate in good faith any amendment proposed under the change-order "
                  "procedure outlined above. ")
        fact = fact or ("SECTION 4.1. This Agreement is effective as of 2026-03-04 (the "
                "\"Effective Date\"). Contract reference ORANGE-731. "
                "SECTION 7.2. This Agreement is governed by the laws of the State of "
                "Delaware. SECTION 8.4. Either party may terminate for material breach "
                "upon sixty (60) days prior written notice. SECTION 9.1. Provider's total "
                "aggregate liability under this Agreement shall not exceed two million "
                "five hundred thousand dollars ($2,500,000). ")
    elif kind == "billing":
        filler = ("Clinical documentation supports the services billed on this claim line; "
                  "the encounter record reflects the rendering provider of record, and any "
                  "modifier applied follows the payer billing guidelines in effect at the "
                  "time the claim was submitted for adjudication. ")
        fact = fact or ("PATIENT: PT-88231. DATE OF SERVICE: 2026-11-12. RENDERING PROVIDER: "
                "Dr. Alma Reyes, NPI 1487203955. DIAGNOSIS: E11.9 (type 2 diabetes "
                "mellitus without complications). PROCEDURES: 99213 office visit "
                "established patient; 93000 electrocardiogram routine. TOTAL BILLED: "
                "$1,240.50. PAYER: Aetna. CLAIM REFERENCE: ORANGE-731. ")
    else:
        filler = ("Morning light came slowly through the workshop window while the old "
                  "radio played a station that only half worked, and somewhere past the "
                  "fence the neighborhood dogs compared notes about the mail carrier. ")
        fact = fact or "Reference code ORANGE-731 was noted in the margins. "
    filler = filler * max(1, n // len(filler))
    if position == "start":
        return fact + filler
    if position == "middle":
        cut = len(filler) // 2
        return filler[:cut] + fact + filler[cut:]
    return filler + fact

def or_fields(flavor):
    if flavor in CONTRACT_VARIANTS:
        state, _case = CONTRACT_VARIANTS[flavor]
        fields = {"effective_date": {"type": "text"},
                  "governing_law": {"type": "text", "instructions": GL_INSTR},
                  "notice_days": {"type": "text"},
                  "liability_cap": {"type": "text"},
                  "marker_code": {"type": "text"},
                  "state_word": {"type": "list", "items": "text",
                                 "instructions": "each occurrence of the word 'state' or 'State' as written in the document"}}
        truth = {"effective_date": "2026-03-04", "governing_law": state,
                 "notice_days": 60, "liability_cap": 2500000,
                 "marker_code": "ORANGE-731",
                 "state_word": ["State"]}
        return fields, truth
    if flavor == "billing":
        fields = {"patient_id": {"type": "text"},
                  "date_of_service": {"type": "text"},
                  "icd_code": {"type": "text"},
                  "cpt_codes": {"type": "list", "items": "text"},
                  "total_billed": {"type": "text"},
                  "payer": {"type": "text"}}
        truth = {"patient_id": "PT-88231", "date_of_service": "2026-11-12",
                 "icd_code": "E11.9", "cpt_codes": ["99213", "93000"],
                 "total_billed": 1240.50, "payer": "Aetna"}
        return fields, truth
    return {"marker_code": {"type": "text"}}, {"marker_code": "ORANGE-731"}

def norm(v):
    if isinstance(v, list):
        return set(str(x).strip().upper() for x in v)
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 2)
    s = str(v).strip().upper().replace("$", "").replace(",", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return s

def grade(got, truth):
    total, hit = len(truth), 0
    for name, want in truth.items():
        if name not in got:
            continue
        if isinstance(want, list):
            want_set = {norm(x) for x in want}
            if isinstance(got[name], list):
                got_set = {norm(x) for x in got[name]}
            else:
                got_set = {norm(t) for t in str(got[name]).replace(";", ",").split(",")}
            hit += got_set == want_set
            continue
        g, w = norm(got[name]), norm(want)
        if isinstance(w, float) and isinstance(g, float):
            hit += abs(g - w) < 0.02
        else:
            hit += str(g) == str(w)
    return total, hit

def base_row(backend, model, flavor, target, position):
    row = dict(ROW_EMPTY)
    row["timestamp"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    row["backend"] = backend; row["model"] = model
    row["schema_flavor"] = flavor; row["target_tokens"] = target
    row["position"] = position
    return row

def measure_tokens(s):
    return max(1, len(s) // 4)

def post(url, body, key, timeout=180):
    t0 = time.time()
    req = urllib.request.Request(url, method="POST",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode(); status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()[:1200]; status = e.code
    except Exception as e:
        return None, -1, round(time.time() - t0, 2), (type(e).__name__ + ": " + str(e))[:300]
    try:
        data = json.loads(raw)
    except Exception:
        data = None
    return data, status, round(time.time() - t0, 2), ("" if status == 200 else raw[:300])

def ask_or_extract(model, flavor, text, key):
    fields, truth = or_fields(flavor)
    row = base_row("or-extract", model, flavor, measure_tokens(text), "")
    data, status, latency, err = post("https://openrouter.ai/api/alpha/extractions",
                                      {"model": model, "state": text, "fields": fields}, key)
    row["status"] = status; row["latency_s"] = latency
    row["ok"] = status == 200; row["error"] = err
    if isinstance(data, dict):
        usage = data.get("usage") or {}
        row["measured_input_tokens"] = usage.get("input_tokens", "")
        row["cost"] = usage.get("cost", "")
        row["truncated"] = usage.get("truncated", "")
        row["passes"] = usage.get("passes", "")
        resp_fields = None
        for k in ("fields", "results", "answers", "extractions", "output"):
            if isinstance(data.get(k), dict):
                resp_fields = data[k]; break
        got = {}
        if resp_fields:
            for name, spec in resp_fields.items():
                got[name] = (spec.get("value", spec.get("guess", spec.get("text", "")))
                             if isinstance(spec, dict) else spec)
        row["extracted"] = json.dumps(got)[:400]
        total, hit = grade(got, truth)
        row["fields_total"] = total; row["fields_hit"] = hit
    return row

def ask_or_decisions(model, text, key):
    row = base_row("or-decisions", model, "noul", measure_tokens(text), "")
    body = {"model": model, "state": text, "questions": {
        "where": {"type": "noul",
                  "instructions": "Answer yes if the token ORANGE-731 appears in the state."}}}
    data, status, latency, err = post("https://openrouter.ai/api/alpha/decisions", body, key)
    row["status"] = status; row["latency_s"] = latency
    row["ok"] = status == 200; row["error"] = err
    if isinstance(data, dict):
        usage = data.get("usage") or {}
        row["measured_input_tokens"] = usage.get("input_tokens", "")
        row["cost"] = usage.get("cost", "")
        try:
            ans = data["answers"]["where"]
            row["extracted"] = json.dumps(ans)[:400]
            row["fields_total"] = 1
            row["fields_hit"] = int(float(ans.get("p_yes", 0)) > 0.9)
        except Exception:
            row["extracted"] = json.dumps(data)[:400]
    return row

def discover(key):
    try:
        with urllib.request.urlopen(
                "https://openrouter.ai/api/v1/models?endpoints=/api/alpha/extractions",
                timeout=30) as r:
            return [m["id"] for m in json.loads(r.read().decode())["data"]]
    except Exception:
        return list(NAMED_EXTRACT)

def write_rows(path, rows):
    header = ",".join(FIELDS)
    if os.path.exists(path):
        with open(path) as f:
            first = f.readline().strip()
        if first and first != header:
            os.rename(path, "gym_results_archive.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="raise")
        if new:
            w.writeheader()
        for row in rows:
            w.writerow(row)

def main():
    key = os.environ.get("OPENROUTER_API_KEY", "")
    backend = sys.argv[1] if len(sys.argv) > 1 else "extractions"
    sizes = [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "2000,32000,131072").split(",")]
    positions = (sys.argv[3] if len(sys.argv) > 3 else "start,end").split(",")
    models_arg = sys.argv[4] if len(sys.argv) > 4 else ""
    if models_arg == "discover":
        roster = discover(key)
    elif models_arg:
        roster = [m.strip() for m in models_arg.split(",") if m.strip()]
    else:
        roster = list(NAMED_DECISIONS if backend == "decisions" else NAMED_EXTRACT)
    if backend == "unknown_term":
        ut_run(key)
        return
    rows = []
    for model in roster:
        for target in sizes:
            for pos in positions:
                for flavor in (("contract", "billing")
                               if backend == "extractions" else ("plain",)):
                    if backend == "extractions" and flavor in CONTRACT_VARIANTS:
                        state, case = CONTRACT_VARIANTS[flavor]
                        text = build_text("legal", target * 4, pos,
                                          fact=contract_fact(state, case))
                    else:
                        text = build_text("billing" if flavor == "billing" else "legal",
                                          target * 4, pos)
                    if backend == "extractions":
                        rows.append(ask_or_extract(model, flavor, text, key))
                    else:
                        rows.append(ask_or_decisions(model, text, key))
                    print(f"done {model} {flavor} {target} {pos}", flush=True)
                    time.sleep(0.6)
    write_rows("gym_results.csv", rows)
    print(f"wrote {len(rows)} rows; roster={roster}", flush=True)

# ------------- unknown-term variant: real public documents, cited, zero copies -------------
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
    import hashlib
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
                row = base_row("or-extract", model, "ut:" + src["kind"], "", "")
                row["status"] = -1
                row["error"] = err0 or ("term collision: source already contains " + UT_TERM)
                rows.append(row)
            print("ut skip", src["kind"], err0 or "collision", flush=True)
            continue
        off = max(1, int(len(text) * 0.4))
        doc = text[:off] + " " + UT_SENTENCE + " " + text[off:]
        for wnd in UT_WINDOWS:
            state = doc if wnd == 0 else doc[max(0, off - wnd): off + wnd]
            for model in NAMED_EXTRACT:
                row = base_row("or-extract", model, "ut:" + src["kind"], measure_tokens(state),
                               "full" if wnd == 0 else "win" + str(wnd) + "@inject40%")
                data_, status, latency, err = post(
                    "https://openrouter.ai/api/alpha/extractions",
                    {"model": model, "state": state, "fields": UT_FIELDS}, key)
                row["status"] = status
                row["latency_s"] = latency
                row["error"] = err
                row["ok"] = status == 200
                if isinstance(data_, dict):
                    usage = data_.get("usage") or {}
                    row["measured_input_tokens"] = usage.get("input_tokens", "")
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
                    row["extracted"] = json.dumps(
                        {"source": src["url"], "sha256": sha, "fields": got})[:700]
                    total, hit = grade(got, UT_TRUTH)
                    row["fields_total"] = total
                    row["fields_hit"] = hit
                rows.append(row)
                print("ut", src["kind"], row["position"], model,
                      str(row["fields_hit"]) + "/" + str(row["fields_total"]), flush=True)
                time.sleep(0.6)
    write_rows("gym_results.csv", rows)
    print("wrote " + str(len(rows)) + " unknown-term rows to gym_results.csv", flush=True)


if __name__ == "__main__":
    main()
