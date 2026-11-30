#!/usr/bin/env python3
"""ut_deterministic.py - the five UT sources through the deterministic
pipeline, then the extractor models read the report instead of raw text.
Stages, in order: regex broad scan, AST tree walk, span validation, tree
diff, content hashing, chunking, cross referencing, normalization. The
report's extracted data is the state the extractor receives. Rows append
to gym_results.csv with a starred backend so provenance is visible.
Existing script untouched; this file only adds.
"""
import hashlib, json, os, re, time
import decisions_gym as dg

PATTERNS = [
    ("dollar",        r"\$\s?\d[\d,]*(?:\.\d+)?"),
    ("percent",       r"\b\d+(?:\.\d+)?%"),
    ("date_iso",      r"\b\d{4}-\d{2}-\d{2}\b"),
    ("date_us",       r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}, \d{4}\b"),
    ("number",        r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+\.\d+\b"),
    ("section_ref",   r"\b[Ss]ection \d+(?:\.\d+)*\b"),
    ("exhibit_ref",   r"\b[Ee]xhibit [A-Z0-9.]+\b"),
    ("defined_term",  r'"([A-Z][A-Za-z0-9 ]{2,40})"'),
    ("email",         r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("url",           r"https?://[^\s\"'<>]+"),
    ("id_token",      r"\b[A-Z]{2,12}-\d{2,8}\b"),
]

def line_table(text):
    offs, tot = [], 0
    for ln in text.splitlines(True):
        offs.append(tot); tot += len(ln)
    offs.append(tot)
    return offs

def to_off(offs, lineno, col):
    if lineno is None: return None
    i = min(max(lineno - 1, 0), len(offs) - 1)
    return offs[i] + (col or 0)

def regex_pass(text):
    hits = []
    for name, pat in PATTERNS:
        for m in re.finditer(pat, text):
            hits.append({"pattern": name, "raw": m.group(0), "start": m.start(),
                         "end": m.end(), "line": text.count("\n", 0, m.start()) + 1})
    hits.sort(key=lambda h: h["start"])
    return hits

def detect(text):
    try:
        ast_parse_probe(text); return "python"
    except Exception: pass
    try:
        json.loads(text); return "json"
    except Exception: pass
    return "text"

def ast_parse_probe(text):
    import ast
    return ast.parse(text)

def py_tree(text, offs):
    import ast
    nodes = []
    def walk(n, depth):
        kind = type(n).__name__
        label = ""
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            label = n.name
        elif isinstance(n, ast.Name):
            label = n.id
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            label = n.value[:60]
        nodes.append({"kind": kind, "label": label, "depth": depth,
                      "start": to_off(offs, getattr(n, "lineno", None), getattr(n, "col_offset", 0)),
                      "end": to_off(offs, getattr(n, "end_lineno", None), getattr(n, "end_col_offset", 0))})
        for ch in ast.iter_child_nodes(n):
            walk(ch, depth + 1)
    walk(ast.parse(text), 0)
    return nodes

def text_tree(text):
    nodes = []; pos = 0
    for b in re.split(r"(\n\s*\n)", text):
        if not b.strip():
            pos += len(b); continue
        s = text.find(b, pos)
        if s < 0: s = pos
        pos = s + len(b)
        st = b.strip()
        kind = "heading" if (len(st) < 80 and (st.isupper() or st.startswith("#"))) else "block"
        nodes.append({"kind": kind, "label": " ".join(st.split())[:60], "depth": 1, "start": s, "end": s + len(b)})
    return nodes

def build(kind, text, offs):
    if kind == "python":
        try: return py_tree(text, offs)
        except SyntaxError: return text_tree(text)
    return text_tree(text)

def span_validation(hits, nodes):
    boxes = [n for n in nodes if n["start"] is not None and n["end"] is not None and n["end"] > n["start"]]
    out = []
    for h in hits:
        best = None
        for n in boxes:
            if n["start"] <= h["start"] and h["end"] <= n["end"]:
                if best is None or (n["end"] - n["start"]) < (best["end"] - best["start"]): best = n
        out.append({"pattern": h["pattern"], "raw": h["raw"],
                    "node": (best["kind"] + ":" + (best["label"] or ""))[:60] if best else "outside-tree"})
    return out

def tree_diff(text, nodes):
    again = build(detect(text), text, line_table(text))
    sig = lambda ns: [(n["kind"], n["label"], n["depth"]) for n in ns]
    return {"mode": "determinism", "identical": sig(nodes) == sig(again), "nodes": len(nodes)}

def chunking(text, nodes):
    tops = [n for n in nodes if n["depth"] == 0]
    if len(tops) < 3: tops = [n for n in nodes if n["depth"] <= 1]
    spans = [(n["start"], n["end"], n["kind"], n["label"]) for n in tops
             if n["start"] is not None and n["end"] and n["end"] > n["start"]]
    if not spans: spans = [(0, len(text), "whole", "")]
    spans.sort()
    chunks = []
    for i, (s, e, k, l) in enumerate(spans):
        seg = text[s:e]
        chunks.append({"i": i, "start": s, "end": e, "kind": k, "label": (l or "")[:50],
                       "chars": len(seg), "text": seg,
                       "sha256_16": hashlib.sha256(seg.encode("utf-8", "replace")).hexdigest()[:16]})
    return chunks

def cross_reference(hits):
    defs = {}; refs = []
    for h in hits:
        if h["pattern"] == "defined_term":
            t = h["raw"].strip('"')
            if t not in defs: defs[t] = {"first_line": h["line"], "uses": 0}
            else: defs[t]["uses"] += 1
        elif h["pattern"] in ("section_ref", "exhibit_ref"):
            refs.append({"type": h["pattern"], "ref": h["raw"], "line": h["line"]})
    return defs, refs

def normalize(hits):
    import datetime
    out = []
    for h in hits:
        raw = h["raw"]; norm = raw
        try:
            if h["pattern"] == "dollar":
                norm = "%.2f" % float(raw.replace("$", "").replace(",", "").strip())
            elif h["pattern"] == "percent":
                norm = "%.4f" % (float(raw.rstrip("%")) / 100.0)
            elif h["pattern"] == "number":
                norm = "%.2f" % float(raw.replace(",", ""))
            elif h["pattern"] == "date_us":
                norm = datetime.datetime.strptime(re.sub(r"\s+", " ", raw).rstrip("."), "%B %d, %Y").date().isoformat()
            elif h["pattern"] == "defined_term":
                norm = raw.strip('"').upper()
            elif h["pattern"] == "id_token":
                norm = raw.upper()
        except Exception: pass
        out.append({"pattern": h["pattern"], "raw": raw, "normalized": norm, "line": h["line"]})
    return out

def build_report(text):
    kind = detect(text)
    offs = line_table(text)
    nodes = build(kind, text, offs)
    hits = regex_pass(text)
    spans = span_validation(hits, nodes)
    diff = tree_diff(text, nodes)
    chunks = chunking(text, nodes)
    defs, refs = cross_reference(hits)
    norm = normalize(hits)
    by_kind = {}
    for n in nodes: by_kind[n["kind"]] = by_kind.get(n["kind"], 0) + 1
    by_pattern = {}
    for h in hits: by_pattern[h["pattern"]] = by_pattern.get(h["pattern"], 0) + 1
    hits_out = [{"pattern": h["pattern"], "raw": h["raw"], "normalized": norm[i]["normalized"],
                 "line": h["line"]} for i, h in enumerate(hits)]
    return {"type": kind,
            "content_hash": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(),
            "tree": {"kind": kind, "nodes": len(nodes), "by_kind": by_kind},
            "regex_pass": {"hits": len(hits), "by_pattern": by_pattern, "values": hits_out},
            "span_validation": {"in_tree": sum(1 for o in spans if o["node"] != "outside-tree"),
                                "outside": sum(1 for o in spans if o["node"] == "outside-tree")},
            "tree_diff": diff,
            "content_hashing": {"file_sha256": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()},
            "chunks": [{"i": c["i"], "kind": c["kind"], "chars": c["chars"],
                        "sha256_16": c["sha256_16"], "text": c["text"]} for c in chunks],
            "cross_referencing": {"defined_terms": defs, "cross_refs": refs}}

def run_source(src, key):
    sha, err0, text = "", "", None
    try:
        data = dg.ut_fetch(src["url"])
        sha = hashlib.sha256(data).hexdigest()
        text = dg.ut_text(src["kind"], data)
    except Exception as e:
        err0 = ("fetch: " + type(e).__name__ + " " + str(e))[:300]
    rows = []
    if text is None or dg.UT_TERM in text:
        for model in dg.NAMED_EXTRACT:
            row = dg.base_row("*or-extract", model, "ut-det:" + src["kind"], "", "")
            row["status"] = -1
            row["error"] = err0 or ("term collision: source already contains " + dg.UT_TERM)
            rows.append(row)
        print("ut-det skip", src["kind"], err0 or "collision", flush=True)
        return rows
    off = max(1, int(len(text) * 0.4))
    doc = text[:off] + " " + dg.UT_SENTENCE + " " + text[off:]
    report = build_report(doc)
    state = json.dumps(report, default=str)
    print("ut-det report", src["kind"], "state chars", len(state),
          "hits", report["regex_pass"]["hits"], "chunks", len(report["chunks"]), flush=True)
    for model in dg.NAMED_EXTRACT:
        row = dg.base_row("*or-extract", model, "ut-det:" + src["kind"], dg.measure_tokens(state), "det-report@full")
        data_, status, latency, err = dg.post("https://openrouter.ai/api/alpha/extractions",
                                              {"model": model, "state": state, "fields": dg.UT_FIELDS}, key)
        row["status"] = status; row["latency_s"] = latency; row["error"] = err; row["ok"] = status == 200
        if isinstance(data_, dict):
            usage = data_.get("usage") or {}
            row["measured_input_tokens"] = usage.get("input_tokens", "")
            row["cost"] = usage.get("cost", "")
            row["truncated"] = usage.get("truncated", "")
            row["passes"] = usage.get("passes", "")
            resp = None
            for k in ("fields", "results", "answers", "extractions", "output"):
                if isinstance(data_.get(k), dict):
                    resp = data_[k]; break
            got = {}
            if resp:
                for name, spec in resp.items():
                    got[name] = (spec.get("value", spec.get("guess", spec.get("text", "")))
                                 if isinstance(spec, dict) else spec)
            row["extracted"] = json.dumps({"source": src["url"], "sha256": sha, "fields": got})[:700]
            total, hit = dg.grade(got, dg.UT_TRUTH)
            row["fields_total"] = total; row["fields_hit"] = hit
        rows.append(row)
        print("ut-det", src["kind"], model, str(row["fields_hit"]) + "/" + str(row["fields_total"]), flush=True)
        time.sleep(0.6)
    return rows

def main():
    key = os.environ.get("OPENROUTER_API_KEY", "")
    total = 0
    for src in dg.UT_SOURCES:
        rows = run_source(src, key)
        dg.write_rows("gym_results.csv", rows)
        total += len(rows)
    print("wrote " + str(total) + " starred det-report rows to gym_results.csv", flush=True)

if __name__ == "__main__":
    main()
