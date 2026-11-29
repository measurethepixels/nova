#!/usr/bin/env python3
"""Frozen scorer wrapper for #1433 v1.7.1 (derived from the #1413 score_halves_v2.py, e8d3c98a; v2 is kept unchanged beside it).

v3 changes vs v2 (nothing else): (a) NAS_MODULES adds stack_config (seti_astro now imports it);
(b) the DEPS/dirty/arm-output check is repeated AFTER score.py returns, and on any change -- or any failure of the
check itself (deleted arm output, missing/unreadable dependency; recorded as UNAVAILABLE:<error>) -- the
scores are invalidated BEFORE further receipt work (scores.json -> scores.INVALID.json, INVALID.json written, exit 5);
(c) env_receipt.json records deps_pre, deps_post and the post-run arm-output hashes.

Original v2 docstring follows.


Scores one arm-set (a half-round or a full round) with the PINNED scorer in this directory
(score.py, sha256 in PINS.json) -- never a live checkout's score.py, and never score_target.py /
verify_inputs.py (which have no DSPX support). Receipt discovery is explicit and local:

  ARMS.json = {"round": str, "ref": "siril", "engines": {name: {"output": path, "output_sha256": hex,
               "status": "ok", "subs_integrated": int, "receipt": path}}}

Fail-closed, all with a visible nonzero exit and message:
  * DEPS.json (checkout commit + clean nas_server/*.py, hashes of every imported nas_server module
    incl. image_analyzer_worker, SEP and other library versions, ASTAP binary, library versions) must
    match the running environment (exit 2);
  * every required arm (default dspx,siril,wbpp) must be present, status ok, and its output file must
    hash to output_sha256 (exit 3);
  * after scoring, scores.json must contain every required arm (exit 4);
  * v3: DEPS, dirty state and arm-output hashes unchanged after scoring, else scores invalidated (exit 5).
Writes <out>/env_receipt.json (DEPS check result, settings.json sha256, scorer sha256).
Usage: score_halves_v2.py ARMS.json OUT_DIR [--require dspx,siril,wbpp] [--emit-deps]
"""
import argparse, hashlib, importlib, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT = Path("/home/USER/SeeStar-Database")
NAS_MODULES = ["__init__", "config", "image_analysis_runner", "image_analyzer", "image_analyzer_worker", "seti_astro", "stack_config"]
LIBS = ["numpy", "scipy", "astropy", "reproject", "xisf", "sep"]
ASTAP = Path("/opt/astap/astap_cli")
SETTINGS = Path("/home/USER/seestar_database/settings.json")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def safe_hash(p):
    """sha256, or an explicit UNAVAILABLE marker (never raises, never equals a real pin)."""
    try:
        return sha256_file(p)
    except Exception as e:  # missing/unreadable/permission/etc.
        return f"UNAVAILABLE:{type(e).__name__}"


def _lib_version(name):
    try:
        return importlib.import_module(name).__version__
    except Exception as e:
        return f"UNAVAILABLE:{type(e).__name__}"


def current_deps():
    """Never raises: an unreadable/missing dependency is recorded as UNAVAILABLE:<error>, which
    cannot match a pinned value, so deps_problems reports it (exit 2 pre-run, exit 5 post-run)."""
    try:
        commit = subprocess.run(["git", "-C", str(CHECKOUT), "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout.strip() or "UNAVAILABLE:git"
    except Exception as e:
        commit = f"UNAVAILABLE:{type(e).__name__}"
    return {"checkout_commit": commit,
            "nas_server": {m: safe_hash(CHECKOUT / "nas_server" / f"{m}.py") for m in NAS_MODULES},
            "astap_cli": safe_hash(ASTAP),
            "libs": {l: _lib_version(l) for l in LIBS},
            "python": sys.version.split()[0]}


def checkout_dirty():
    """Tracked-file changes under nas_server/*.py (the code analysis imports); data files ignored."""
    r = subprocess.run(["git", "-C", str(CHECKOUT), "status", "--porcelain", "--untracked-files=no",
                        "--", "nas_server/*.py"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "git status failed"


def deps_problems(pinned, now):
    out = []
    for k in ("checkout_commit", "nas_server", "astap_cli", "libs", "python"):
        if pinned.get(k) != now.get(k):
            out.append(f"{k}: pinned {pinned.get(k)} != current {now.get(k)}")
    dirty = checkout_dirty()
    if dirty:
        out.append(f"checkout has uncommitted nas_server/*.py changes: {dirty}")
    return out


def arm_problems(arms, required, hasher=safe_hash):
    out = []
    eng = arms.get("engines", {})
    for r in required:
        a = eng.get(r)
        if not a:
            out.append(f"required arm missing: {r}"); continue
        if a.get("status") != "ok":
            out.append(f"{r}: status {a.get('status')!r} != 'ok'")
        if not isinstance(a.get("subs_integrated"), int):
            out.append(f"{r}: subs_integrated missing")
        p = Path(a.get("output", ""))
        if not p.is_file():
            out.append(f"{r}: output file missing {p}")
        elif hasher(p) != a.get("output_sha256"):
            out.append(f"{r}: output sha256 mismatch")
    return out


def post_run_problems(pinned, arms, required):
    """Same checks as before scoring, repeated after: an environment/input change during the run invalidates it.
    Any failure of the check itself is also a problem (fail closed), never an uncaught exception."""
    try:
        return deps_problems(pinned, current_deps()) + arm_problems(arms, required)
    except Exception as e:
        return [f"post-run check failed: {type(e).__name__}: {e}"]


def invalidate(out, reasons):
    """Make scores unusable: runs BEFORE any further receipt work, and itself best-effort per step."""
    errs = []
    for step in (lambda: (out / "scores.json").exists() and (out / "scores.json").rename(out / "scores.INVALID.json"),
                 lambda: (out / "INVALID.json").write_text(json.dumps({"reason": reasons}, indent=1))):
        try:
            step()
        except Exception as e:
            errs.append(f"{type(e).__name__}: {e}")
    if (out / "scores.json").exists():  # rename failed: delete as last resort
        try:
            (out / "scores.json").unlink()
        except Exception as e:
            errs.append(f"unlink: {type(e).__name__}: {e}")
    return errs


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("arms"); ap.add_argument("out")
    ap.add_argument("--require", default="dspx,siril,wbpp")
    ap.add_argument("--emit-deps", action="store_true")
    a = ap.parse_args(argv)
    if a.emit_deps:
        (HERE / "DEPS.json").write_text(json.dumps(current_deps(), indent=1) + "\n")
        print("wrote DEPS.json"); return 0
    pinned, now = json.loads((HERE / "DEPS.json").read_text()), current_deps()
    probs = deps_problems(pinned, now)
    if probs:
        print("DEPS MISMATCH (refusing to score):\n  " + "\n  ".join(probs), file=sys.stderr); return 2
    pins = json.loads((HERE / "PINS.json").read_text())
    if sha256_file(HERE / "score.py") != pins["scorer"]["score.py"]:
        print("score.py does not match PINS.json", file=sys.stderr); return 2
    arms = json.loads(Path(a.arms).read_text())
    required = [r for r in a.require.split(",") if r]
    if arms.get("ref", "siril") not in required:
        print("reference arm must be a required arm", file=sys.stderr); return 3
    probs = arm_problems(arms, required)
    if probs:
        print("ARM CHECK FAILED (refusing to score):\n  " + "\n  ".join(probs), file=sys.stderr); return 3
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    spec = {"round": arms["round"], "ref": arms.get("ref", "siril"),
            "n": {e: arms["engines"][e]["subs_integrated"] for e in required},
            "outputs": {e: arms["engines"][e]["output"] for e in required}, "out": str(out)}
    (out / "score_spec.json").write_text(json.dumps(spec, indent=1))
    (out / "env_receipt.json").write_text(json.dumps({
        "deps_ok": True, "deps": now, "score_py_sha256": sha256_file(HERE / "score.py"),
        "settings_json_sha256": sha256_file(SETTINGS) if SETTINGS.is_file() else None,
        "arms_sha256": hashlib.sha256(Path(a.arms).read_bytes()).hexdigest()}, indent=1))
    r = subprocess.run([sys.executable, str(HERE / "score.py"), str(out / "score_spec.json")])
    post = post_run_problems(pinned, arms, required)
    if post:
        errs = invalidate(out, post)  # first: nothing below may leave valid-looking scores behind
        print("ENVIRONMENT CHANGED DURING SCORING (scores invalidated):\n  " + "\n  ".join(post + errs), file=sys.stderr)
    try:
        rec = json.loads((out / "env_receipt.json").read_text())
        rec.update({"deps_pre": rec.pop("deps"), "deps_post": current_deps(), "post_run_problems": post,
                    "post_run_arm_hashes": {e: safe_hash(arms["engines"][e]["output"]) for e in required}})
        (out / "env_receipt.json").write_text(json.dumps(rec, indent=1))
    except Exception as e:
        if not post:  # receipt could not be completed: scores are not trustworthy
            post = [f"receipt write failed: {type(e).__name__}: {e}"]
            invalidate(out, post)
            print("RECEIPT FAILED (scores invalidated):\n  " + post[0], file=sys.stderr)
    if post:
        return 5
    if r.returncode != 0:
        print(f"score.py exit {r.returncode}", file=sys.stderr); return r.returncode
    try:
        got = set(json.loads((out / "scores.json").read_text())["engines"])
    except (OSError, ValueError, KeyError):
        got = set()
    if not set(required) <= got:
        print(f"MISSING ARMS IN SCORES (solve failed?): {sorted(set(required) - got)}", file=sys.stderr); return 4
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
