"""Command line. Five commands:

  python3 -m harness extract --archive b323 --run 2026-12-03
      reads the archive, writes derived/claims_b323_<run>.jsonl (one line per
      page) and derived/objects_b323_<run>.jsonl (one line per object ID)
  python3 -m harness audit  --archive b323 --run 2026-12-03
      independent re-check of every claim -> derived/audit_b323_<run>.jsonl
  python3 -m harness sample --archive b323 --run 2026-12-03
      50-page sheet with blank human columns -> derived/sheet_b323_<run>.tsv
  python3 -m harness score  --archive b323 --run 2026-12-03
      two numbers from the filled sheet
  python3 -m harness llm    --archive b323 --run 2026-12-03 [--dry-run]
      the single model call point, sidecar output only
  python3 -m harness check  --archive b323 --run 2026-12-03
      integrity: archive untouched, rerun byte-identical, audit clean
"""

import argparse
import datetime
import glob
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from harness.config import Config          # noqa: E402
from harness import engine, audit, eval, llm_slot, benchmark, reader  # noqa: E402


def derived_dir():
    d = os.path.join(ROOT, "derived")
    os.makedirs(d, exist_ok=True)
    return d


def cmd_extract(args):
    cfg = Config(ROOT, args.archive)
    derived = derived_dir()
    files = sorted(glob.glob(os.path.join(ROOT, cfg.layout["glob"])))
    claims_path = os.path.join(derived, f"claims_{args.archive}_{args.run}.jsonl")
    n_ev = n_dest = 0
    with open(claims_path, "w", encoding="utf-8") as out:
        for path in files:
            rec = json.load(open(path, encoding="utf-8"))
            text = rec.get(cfg.layout["text_field"]) or ""
            doc_id = os.path.basename(path)[:-5]
            c = engine.extract_page(doc_id, path, text, cfg)
            n_ev += len(c["events"])
            n_dest += sum(1 for e in c["events"] if e["destination_found"])
            out.write(json.dumps(c, ensure_ascii=False) + "\n")
    claims = [json.loads(l) for l in open(claims_path, encoding="utf-8")]
    objects = engine.group_objects(claims)
    obj_path = os.path.join(derived, f"objects_{args.archive}_{args.run}.jsonl")
    with open(obj_path, "w", encoding="utf-8") as out:
        for o in objects:
            out.write(json.dumps(o, ensure_ascii=False) + "\n")
    n_id = sum(1 for c in claims if c["ids"])
    n_mov = sum(1 for c in claims if c["movement_mentioned"])
    n_gap = sum(1 for c in claims if c["ids"] and c["movement_mentioned"]
                and not c["shipments_found"])
    print(f"{len(files)} pages -> {claims_path}")
    print(f"  pages with an object ID: {n_id}, with a movement word: {n_mov}, "
          f"events: {n_ev}, events with a destination: {n_dest}")
    print(f"  llm trigger pages (ID + movement, no destination): {n_gap}")
    print(f"{len(objects)} object records -> {obj_path}")
    return 0


def cmd_audit(args):
    return audit.main(args.archive, args.run, derived_dir())


def cmd_sample(args):
    cfg = Config(ROOT, args.archive)
    eval.sample(args.archive, args.run, derived_dir(),
                os.path.join(ROOT, "config", args.archive), cfg.layout)
    return 0


def cmd_score(args):
    return eval.score(args.archive, args.run, derived_dir(),
                      os.path.join(ROOT, "config", args.archive))


def cmd_llm(args):
    return llm_slot.main(["--archive", args.archive, "--run", args.run]
                         + (["--dry-run"] if args.dry_run else [])
                         + (["--limit", str(args.limit)] if args.limit else []))


def cmd_benchmark(args):
    argv = ["--archive", args.archive, "--run", args.run, "--reference", args.reference]
    if getattr(args, "llm", None):
        argv += ["--llm", args.llm]
    return benchmark.main(argv)


def cmd_read(args):
    argv = ["--archive", args.archive, "--run", args.run,
            "--temp", str(args.temp), "--tag", args.tag]
    if args.sample:
        argv += ["--sample", str(args.sample)]
    if args.limit:
        argv += ["--limit", str(args.limit)]
    if args.docs:
        argv += ["--docs", args.docs]
    if args.model:
        argv += ["--model", args.model]
    if getattr(args, "model_b", None):
        argv += ["--model-b", args.model_b]
    if args.think:
        argv += ["--think"]
    if getattr(args, "save_raw", False):
        argv += ["--save-raw"]
    return reader.main(argv)


def cmd_check(args):
    cfg = Config(ROOT, args.archive)
    derived = derived_dir()
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS  " if cond else "FAIL  ") + name + (f"  ({detail})" if detail else ""))

    files = sorted(glob.glob(os.path.join(ROOT, cfg.layout["glob"])))
    check("archive readable", len(files) > 0, f"{len(files)} records")
    derived_keys = {"ids", "objects", "events", "owners", "claims"}
    bad = 0
    for path in files[:200]:
        rec = json.load(open(path, encoding="utf-8"))
        if derived_keys & set(rec):
            bad += 1
    check("archive has no derived keys", bad == 0, f"{bad} touched in first 200")

    claims = os.path.join(derived, f"claims_{args.archive}_{args.run}.jsonl")
    check("claims file exists", os.path.exists(claims))
    if os.path.exists(claims):
        digest = hashlib.md5(open(claims, "rb").read()).hexdigest()
        tmp_run = args.run + "-rerun"
        subprocess.run([sys.executable, "-m", "harness", "extract",
                        "--archive", args.archive, "--run", tmp_run],
                       check=True, capture_output=True, cwd=ROOT)
        digest2 = hashlib.md5(open(os.path.join(
            derived, f"claims_{args.archive}_{tmp_run}.jsonl"), "rb").read()).hexdigest()
        os.remove(os.path.join(derived, f"claims_{args.archive}_{tmp_run}.jsonl"))
        os.remove(os.path.join(derived, f"objects_{args.archive}_{tmp_run}.jsonl"))
        check("rerun is byte-identical", digest == digest2, digest[:8])

    audit_path = os.path.join(derived, f"audit_{args.archive}_{args.run}.jsonl")
    if os.path.exists(audit_path):
        rows = [json.loads(l) for l in open(audit_path, encoding="utf-8")]
        bad = [r for r in rows if not r["passed"]]
        check("audit clean", not bad, f"{len(rows) - len(bad)}/{len(rows)} pages pass")
    else:
        check("audit clean", False, "run audit first")
    print("ALL PASS" if ok else "FAILURES PRESENT")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(prog="harness")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, extra in (
            ("extract", cmd_extract, []),
            ("audit", cmd_audit, []),
            ("sample", cmd_sample, []),
            ("score", cmd_score, []),
            ("benchmark", cmd_benchmark, [("--reference", {"required": True}),
                                         ("--llm", {"default": None})]),
            ("check", cmd_check, []),
            ("llm", cmd_llm, [("--dry-run", {"action": "store_true"}),
                             ("--limit", {"type": int, "default": 0})]),
            ("read", cmd_read, [("--sample", {"type": int, "default": 0}),
                                ("--limit", {"type": int, "default": 0}),
                                ("--docs", {"default": ""}),
                                ("--temp", {"type": float, "default": 0.2}),
                                ("--model", {"default": "gemma4-e2b-instruct"}),
                                ("--model-b", {"default": None}),
                                ("--tag", {"default": "t0.2"}),
                                ("--think", {"action": "store_true"}),
                                ("--save-raw", {"action": "store_true",
                                                "dest": "save_raw"})])):
        p = sub.add_parser(name)
        p.add_argument("--archive", required=True)
        p.add_argument("--run", default=datetime.date.today().isoformat())
        for flag, kw in extra:
            p.add_argument(flag, **kw)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
