#!/usr/bin/env python3
"""
decisions_gym.py - staged context / marker tester for decision + extraction APIs.

Backends:
  openrouter  POST https://openrouter.ai/api/alpha/decisions    (Jev-style decisions)
  sd-extract  POST https://api.scaledown.xyz/v1/chat/completions, model "extract"
  all         both

Roster: with --roster auto (default), the openrouter backend fetches OpenRouter's
public model catalog and keeps every decision model priced at or under
--max-input-price USD per million input tokens, so the gym always plays with the
live roster (Perplexity, Clef, Mercury, Baseten, LingDT, ...). Fallback roster
below is used if the catalog can't be read.

Experiment design:
  - grow the measured input in stages
  - park a known marker (ORANGE-731) at a chosen depth
  - ask the SAME question every run; record measured tokens, answer, cost, error
  - decisions: noul "is the marker present?" -> p_yes
  - sd-extract: JSON schema asks for the marker string -> graded right/wrong

Results append to gym_results.csv (one row per run).
"""
import argparse, csv, json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

MARKER = "ORANGE-731"
FILLER = ("The file includes routine administrative findings, scheduling notes, "
          "attachments, and procedural language repeated across sections. ")
DEFAULT_ROSTER = [
    "typesafe/jev-1.14",
    "cloudflare/clef-flash",
    "inception/mercury-decide",
    "liquid/d1.2",
    "baseten/groundhog-1",
    "baseten/bison-1",
    "antdigital/lingdt-decision-fast-1.0:free",
]
FIELDS = ["timestamp", "backend", "model", "target_tokens", "position",
          "measured_input_tokens", "p_yes", "confidence", "cost",
          "extracted", "hit", "latency_s", "ok", "status", "error"]
ROW_EMPTY = {f: "" for f in FIELDS}

def build_state(approx_tokens: int, position: str) -> str:
    """Filler text sized to ~approx_tokens, marker parked at a depth."""
    target_chars = int(approx_tokens * 4.8)   # raised from 3.8: measured filler runs ~2.2 chars/token
    filler = (FILLER * (target_chars // len(FILLER) + 1))[:target_chars]
    marker = f" [MARKER {MARKER}] "
    if position == "start":
        return marker + filler
    if position == "end":
        return filler + marker
    cut = len(filler) // 2
    return filler[:cut] + marker + filler[cut:]

def post(url: str, body: dict, key: str, auth_header: str, timeout: int = 180):
    value = f"Bearer {key}" if auth_header.lower() == "authorization" else key
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", auth_header: value})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read()), r.status, round(time.time() - t0, 2), ""
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        return None, e.code, round(time.time() - t0, 2), detail
    except Exception as e:
        return None, "", round(time.time() - t0, 2), str(e)[:300]

def get_roster(max_price: float):
    """Live decision-model roster from OpenRouter's public catalog, price-filtered."""
    try:
        req = urllib.request.Request("https://openrouter.ai/api/v1/models",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read()).get("data", [])
    except Exception as e:
        print(f"roster fetch failed ({str(e)[:80]}); using fallback roster")
        return list(DEFAULT_ROSTER), []
    roster, skipped = [], []
    for m in data:
        mods = m.get("output_modalities") \
            or (m.get("architecture") or {}).get("output_modalities") or []
        if "decisions" not in mods:
            continue
        try:
            ppm = float((m.get("pricing") or {}).get("prompt") or 0) * 1_000_000
        except (TypeError, ValueError):
            ppm = 0.0
        if ppm > max_price:
            skipped.append(f"{m['id']} (${ppm:.2f}/M)")
        else:
            roster.append(m["id"])
    if not roster:
        print("no decision models found in catalog; using fallback roster")
        return list(DEFAULT_ROSTER), skipped
    return roster, skipped

EXTRACT_SCHEMA = {
    "name": "marker_extraction",
    "strict": True,
    "schema": {"type": "object",
               "properties": {"marker": {"type": "string",
                              "description": f"The marker code appearing in the text "
                                             f"(format like {MARKER}); write NONE if none appears"}},
               "required": ["marker"], "additionalProperties": False},
}

def ask_decision(model: str, text: str, key: str, row: dict) -> dict:
    body = {"model": model, "state": text,
            "questions": {"marker": {"type": "noul",
                                     "instructions": f"Is the exact marker {MARKER} present in the state?"}}}
    data, status, latency, err = post("https://openrouter.ai/api/alpha/decisions",
                                      body, key, "Authorization")
    return harvest_decision(data, status, latency, err, row)

def harvest_decision(data, status, latency, err, row: dict) -> dict:
    row["timestamp"] = datetime.now(timezone.utc).isoformat()
    row.update(status=status, latency_s=latency, ok=status == 200, error=err)
    if data:
        ans = (data.get("answers") or {}).get("marker") or {}
        usage = data.get("usage") or {}
        row.update(measured_input_tokens=usage.get("input_tokens", ""),
                   cost=usage.get("cost", ""),
                   p_yes=ans.get("noul", ans.get("probability", "")),
                   confidence=ans.get("confidence", ""))
    return row

def ask_sd_extract(text: str, key: str, row: dict) -> dict:
    body = {"model": "extract",
            "messages": [{"role": "user", "content": text}],
            "response_format": {"type": "json_schema", "json_schema": EXTRACT_SCHEMA}}
    data, status, latency, err = post("https://api.scaledown.xyz/v1/chat/completions",
                                      body, key, "x-api-key")
    return harvest_extract(data, status, latency, err, row)

def harvest_extract(data, status, latency, err, row: dict) -> dict:
    row["timestamp"] = datetime.now(timezone.utc).isoformat()
    row.update(status=status, latency_s=latency, ok=status == 200, error=err)
    if data:
        try:
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            val = json.loads(content).get("marker", "")
        except Exception:
            val = ""
        usage = data.get("usage") or {}
        row.update(measured_input_tokens=usage.get("prompt_tokens", ""),
                   extracted=val, hit=(str(val).strip().upper() == MARKER),
                   cost=usage.get("cost", ""))
    return row

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="all", choices=["openrouter", "sd-extract", "all"])
    ap.add_argument("--model", action="append", default=[],
                    help="force specific decision model ids; repeatable (overrides roster)")
    ap.add_argument("--roster", default="auto", choices=["auto", "fallback"])
    ap.add_argument("--max-input-price", type=float, default=0.25,
                    help="skip roster models above this USD per million input tokens")
    ap.add_argument("--sizes", default="1000,8000,32000,70000,131072,200000",
                    help="approx token targets, comma-separated")
    ap.add_argument("--positions", default="start,middle,end")
    ap.add_argument("--out", default="gym_results.csv")
    ap.add_argument("--sleep", type=float, default=0.6, help="seconds between calls")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    sizes = [int(s) for s in args.sizes.split(",")]
    positions = [p.strip() for p in args.positions.split(",")]
    or_key = os.environ.get("OPENROUTER_API_KEY", "")
    sd_key = os.environ.get("SCALEDOWN_API_KEY", "")

    if args.dry_run:
        for s in sizes:
            for p in positions:
                print(f"target={s:>7} pos={p:<6} chars={len(build_state(s, p)):>7}")
        return

    skipped = []
    if args.model:
        roster = list(args.model)
    elif args.roster == "auto":
        roster, skipped = get_roster(args.max_input_price)
    else:
        roster, skipped = list(DEFAULT_ROSTER), []
    print(f"decision roster ({len(roster)}): {', '.join(roster)}")
    if skipped:
        print(f"skipped over the price cap: {', '.join(skipped)}")

    runs = []
    for s in sizes:
        for p in positions:
            text = build_state(s, p)
            if args.backend in ("openrouter", "all"):
                if not or_key:
                    runs.append({**ROW_EMPTY, "backend": "openrouter", "model": "(roster)",
                                 "target_tokens": s, "position": p,
                                 "error": "SKIPPED: no OPENROUTER_API_KEY"})
                else:
                    for m in roster:
                        runs.append(ask_decision(m, text, or_key,
                                    {**ROW_EMPTY, "backend": "openrouter", "model": m,
                                     "target_tokens": s, "position": p}))
                        time.sleep(args.sleep)
            if args.backend in ("sd-extract", "all"):
                if not sd_key:
                    runs.append({**ROW_EMPTY, "backend": "sd-extract", "model": "extract",
                                 "target_tokens": s, "position": p,
                                 "error": "SKIPPED: no SCALEDOWN_API_KEY"})
                else:
                    runs.append(ask_sd_extract(text, sd_key,
                                {**ROW_EMPTY, "backend": "sd-extract", "model": "extract",
                                 "target_tokens": s, "position": p}))
                    time.sleep(args.sleep)

    exists = os.path.exists(args.out)
    with open(args.out, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if not exists:
            w.writeheader()
        w.writerows(runs)

    print(f"\n{'backend':<11}{'model':<42}{'target':>8}{'pos':>8}{'measured':>10}"
          f"{'p_yes':>8}{'hit':>6}{'cost':>10}  status")
    for r in runs:
        print(f"{r['backend']:<11}{r['model'][:42]:<42}{r['target_tokens']:>8}{r['position']:>8}"
              f"{str(r['measured_input_tokens']):>10}{str(r['p_yes'])[:6]:>8}"
              f"{str(r['hit'])[:5]:>6}{str(r['cost'])[:8]:>10}  {r['status']}")
    print(f"\n{len(runs)} runs appended to {args.out}")

if __name__ == "__main__":
    main()
