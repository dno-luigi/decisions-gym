#!/usr/bin/env python3
"""
decisions_gym.py - staged context / marker-position tester for decision APIs.

Backends:
  openrouter  POST https://openrouter.ai/api/alpha/decisions   (Jev-style)
  scaledown   POST https://api.scaledown.xyz/v1/scaledown      (same Jev shape)

Experiment design (per the Decisions docs):
  - grow the measured input in stages
  - park a known marker (ORANGE-731) at a chosen depth
  - ask the SAME noul question every run
  - record usage.input_tokens, the answer probability, and any error

Usage:
  export OPENROUTER_API_KEY=sk-or-...        # for the openrouter backend
  export SCALEDOWN_API_KEY=...               # optional, for the scaledown backend
  python3 decisions_gym.py                          # defaults, openrouter
  python3 decisions_gym.py --model typesafe/jev-1.14
  python3 decisions_gym.py --backend both --positions end,middle
  python3 decisions_gym.py --dry-run                # no API calls, prints sizes

Results append to gym_results.csv (one row per run).
"""
import argparse, csv, json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

MARKER = "ORANGE-731"
FILLER = ("The file includes routine administrative findings, scheduling notes, "
          "attachments, and procedural language repeated across sections. ")
FIELDS = ["timestamp", "backend", "model", "target_tokens", "position",
          "measured_input_tokens", "p_yes", "confidence", "cost",
          "latency_s", "ok", "status", "error"]
ROW_EMPTY = {f: "" for f in FIELDS}

def build_state(approx_tokens: int, position: str) -> str:
    """Filler text sized to ~approx_tokens, with the marker parked at a depth."""
    target_chars = int(approx_tokens * 3.8)          # rough; measured tokens logged anyway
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

def ask_openrouter(model: str, text: str, key: str, row: dict) -> dict:
    body = {"model": model, "state": text,
            "questions": {"marker": {"type": "noul",
                                     "instructions": f"Is the exact marker {MARKER} present in the state?"}}}
    data, status, latency, err = post("https://openrouter.ai/api/alpha/decisions", body, key, "Authorization")
    return harvest(data, status, latency, err, row)

def ask_scaledown(text: str, key: str, row: dict) -> dict:
    body = {"model": "classify-1", "state": {"text": text},
            "questions": {"marker": {"type": "noul",
                                     "instructions": f"Is the exact marker {MARKER} present in the state?"}}}
    data, status, latency, err = post("https://api.scaledown.xyz/v1/scaledown", body, key, "x-api-key")
    return harvest(data, status, latency, err, row)

def harvest(data, status, latency, err, row: dict) -> dict:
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

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="openrouter", choices=["openrouter", "scaledown", "both"])
    ap.add_argument("--model", action="append", default=[],
                    help="OpenRouter decision model id; repeatable. Default: typesafe/jev-1.14")
    ap.add_argument("--sizes", default="1000,8000,32000,70000,131072,200000",
                    help="approx token targets, comma-separated")
    ap.add_argument("--positions", default="start,middle,end")
    ap.add_argument("--out", default="gym_results.csv")
    ap.add_argument("--sleep", type=float, default=1.0, help="seconds between runs")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    models = args.model or ["typesafe/jev-1.14"]
    sizes = [int(s) for s in args.sizes.split(",")]
    positions = [p.strip() for p in args.positions.split(",")]
    or_key = os.environ.get("OPENROUTER_API_KEY", "")
    sd_key = os.environ.get("SCALEDOWN_API_KEY", "")

    if args.dry_run:
        for s in sizes:
            for p in positions:
                t = build_state(s, p)
                print(f"target={s:>7} pos={p:<6} chars={len(t):>7}")
        return

    runs = []
    for s in sizes:
        for p in positions:
            text = build_state(s, p)
            if args.backend in ("openrouter", "both"):
                for m in models:
                    if not or_key:
                        sys.exit("Set OPENROUTER_API_KEY (or use --dry-run).")
                    runs.append(ask_openrouter(m, text, or_key,
                                {**ROW_EMPTY, "backend": "openrouter", "model": m,
                                 "target_tokens": s, "position": p}))
                    time.sleep(args.sleep)
            if args.backend in ("scaledown", "both"):
                if not sd_key:
                    sys.exit("Set SCALEDOWN_API_KEY for the scaledown backend (or skip it).")
                runs.append(ask_scaledown(text, sd_key,
                            {**ROW_EMPTY, "backend": "scaledown", "model": "classify-1",
                             "target_tokens": s, "position": p}))
                time.sleep(args.sleep)

    exists = os.path.exists(args.out)
    with open(args.out, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if not exists:
            w.writeheader()
        w.writerows(runs)

    print(f"\n{'backend':<11}{'model':<28}{'target':>8}{'pos':>8}{'measured':>10}{'p_yes':>8}{'cost':>10}  status")
    for r in runs:
        print(f"{r['backend']:<11}{r['model']:<28}{r['target_tokens']:>8}{r['position']:>8}"
              f"{str(r['measured_input_tokens']):>10}{str(r['p_yes'])[:6]:>8}{str(r['cost'])[:8]:>10}  {r['status']}")
    print(f"\n{len(runs)} runs appended to {args.out}")

if __name__ == "__main__":
    main()
