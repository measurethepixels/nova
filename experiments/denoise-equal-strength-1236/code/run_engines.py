"""#1236 equal-strength study (plan v4 sha256 15e5eabe..., Codex PASS 5810). Jeff's go 2026-11-28 ("Run it").

Engine runs only. No scoring here. Usage: run_engines.py UNIT [SEEDS...]
  UNIT in {native, pi, prism, cc}; default seed order S2, S3, S1 (calibration seed first).
Every output lands at OUT/<target>/<seed>/<arm>/<setting>.fits; one runs.tsv row is appended (open/write/close)
only after the output file is closed and hashed. Existing outputs whose row is present are skipped (resumable).
Settings grids/defaults come from pins.json (written by make_pins.py before any run).
"""
import hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
import numpy as np
from astropy.io import fits

ES = Path("<archive>/B2/equal-strength-20261128")
OUT = ES / "outputs"
MASTERS = Path("<archive>/sliceC/run_20261109_151158")
W = Path("<scratch>")
PINS = json.loads((ES / "pins.json").read_text())
TARGETS = {"M-16": "M16", "M-51": "M51", "NGC-6888": "NGC6888"}
TSV = ES / "runs.tsv"
HDR = "unit\ttarget\tseed\tarm\tsetting\tok\tseconds\tinput_sha256\tengine_input_sha256\toutput_sha256\tnote\n"


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 24), b""):
            h.update(b)
    return h.hexdigest()


def done_keys():
    if not TSV.exists():
        return set()
    k = set()
    for ln in TSV.read_text().splitlines()[1:]:
        c = ln.split("\t")
        if len(c) >= 6 and c[5] == "True":
            k.add(tuple(c[1:5]))
    return k


def rec(unit, t, s, arm, setting, ok, secs, isha, esha, outp, note=""):
    osha = sha(outp) if ok and Path(outp).exists() else "none"
    line = f"{unit}\t{t}\t{s}\t{arm}\t{setting}\t{ok}\t{secs:.1f}\t{isha}\t{esha}\t{osha}\t{note}\n"
    new = not TSV.exists()
    with open(TSV, "a") as f:  # open, write one complete row, close (no long-lived handle)
        if new:
            f.write(HDR)
        f.write(line)
    print(line.strip(), flush=True)


def engine_input(t, s):
    """float32 copy of the frozen master (same convention as user-arms2)."""
    src = MASTERS / f"{TARGETS[t]}_{s}.fit"
    d = W / "inputs"; d.mkdir(parents=True, exist_ok=True)
    cp = d / f"{t}_{s}.fits"
    if not cp.exists():
        fits.writeto(cp, np.asarray(fits.getdata(src), dtype=np.float32), overwrite=True)
    os.chmod(cp, 0o644)
    return src, PINS["inputs"][TARGETS[t]][s]["sha256"], cp, sha(cp)


def outpath(t, s, arm, setting):
    p = OUT / t / s / arm / f"{setting}.fits"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def run(cmd, log, **kw):
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, **kw)
    Path(log).write_text(p.stdout[-20000:] + p.stderr[-20000:])
    return p.returncode, time.time() - t0


def unit_native(seeds):
    g = PINS["grids"]; dk = done_keys()
    # Per seed (S2 first): NXT for every target (defines L0, feeds detector validation), then GraXpert and DeepSNR.
    for s in seeds:
      for phase in ("nxt", "rest"):
        for t in TARGETS:
          if phase == "nxt":
            src, isha, cp, esha = engine_input(t, s)
            for a in sorted(g["nxt"], key=lambda v: (v != 0.70, v)):  # 0.70 control first
                st = f"dn{a:.2f}"
                if (t, s, "nxt", st) in dk: continue
                o = outpath(t, s, "nxt", st); o.unlink(missing_ok=True)
                rc, dt = run(["/opt/rc-astro/rc-astro", "--no-banner", "nxt", "--device", "cpu", "--dn", f"{a}", str(cp), "-o", str(o)], o.with_suffix(".log"))
                rec("native", t, s, "nxt", st, rc == 0 and o.exists(), dt, isha, esha, o, f"rc={rc}")
          else:
            src, isha, cp, esha = engine_input(t, s)
            # GraXpert 3.0.2 native strength grid + default (0.5) blend endpoint
            for a in sorted(set(g["graxpert"] + [PINS["defaults"]["graxpert"]["strength"]])):
                st = f"s{a:.2f}"
                if (t, s, "graxpert", st) in dk: continue
                o = outpath(t, s, "graxpert", st); base = o.with_suffix(""); o.unlink(missing_ok=True)
                rc, dt = run([PINS["engines"]["graxpert"]["binary"], str(cp), "-cli", "-cmd", "denoising", "-output", str(base),
                              "-gpu", "false", "-ai_version", "3.0.2", "-strength", f"{a}", "-batch_size", "4"], o.with_suffix(".log"))
                rec("native", t, s, "graxpert", st, rc == 0 and o.exists(), dt, isha, esha, o, f"rc={rc}")
            # DeepSNR default only (blend workflow); local binary, never copied
            st = "default"
            if (t, s, "deepsnr", st) not in dk:
                o = outpath(t, s, "deepsnr", st); o.unlink(missing_ok=True)
                rc, dt = run(["./deepsnr", "--input", str(cp), "--output", str(o), "--model", "2", "--linear"], o.with_suffix(".log"),
                             cwd=PINS["engines"]["deepsnr"]["dir"])
                rec("native", t, s, "deepsnr", st, rc == 0 and o.exists(), dt, isha, esha, o, f"rc={rc}")


def unit_prism(seeds):
    C = PINS["engines"]["prism"]["container"]; dk = done_keys()
    for s in seeds:
        for t in TARGETS:
            src, isha, cp, esha = engine_input(t, s)
            d = W / "prism" / f"{t}_{s}"; d.mkdir(parents=True, exist_ok=True); os.chmod(d, 0o777)
            shutil.copy(cp, d / "input.fits"); os.chmod(d / "input.fits", 0o666)
            for m in PINS["defaults"]["prism"]["tiers"]:
                if (t, s, m, "default") in dk: continue
                o = outpath(t, s, m, "default"); tmp = d / f"{m}.fits"; tmp.unlink(missing_ok=True)
                rc, dt = run(["docker", "exec", "--user", "1000:1000", C, "/opt/syqon/usr/bin/syqon-cli", "-m", m, "--domain", "linear",
                              "--precision", "f32", "--overwrite", str(d / "input.fits"), str(tmp)], o.with_suffix(".log"))
                ok = rc == 0 and tmp.exists()
                if ok: shutil.copy(tmp, o)
                rec("prism", t, s, m, "default", ok, dt, isha, esha, o, f"rc={rc}")


def unit_cc(seeds):
    sys.path.insert(0, "~/SeeStar-Database")
    from nas_server import seti_astro as sa
    dk = done_keys(); g = PINS["grids"]["cosmicclarity"]; dflt = PINS["defaults"]["cosmicclarity"]
    for s in seeds:
        for t in TARGETS:
            src, isha, cp, esha = engine_input(t, s)
            jobs = [("default", dflt["denoise_luma"], dflt["denoise_color"])] + [(f"s{a:.2f}", a, round(a * g["color_over_luma"], 6)) for a in g["strength"]]
            for st, lu, co in jobs:
                if (t, s, "cosmicclarity", st) in dk: continue
                o = outpath(t, s, "cosmicclarity", st); o.unlink(missing_ok=True); t0 = time.time()
                r = sa.cc_denoise_inprocess(str(cp), str(o), denoise_luma=lu, denoise_color=co, use_gpu=False)
                rec("cc", t, s, "cosmicclarity", st, bool(r.get("ok")) and o.exists(), time.time() - t0, isha, esha, o,
                    f"luma={lu} color={co} {r.get('error', '')}")


def unit_pi(seeds):
    dk = done_keys(); pw = W / "pi"; pw.mkdir(parents=True, exist_ok=True)
    if not (pw / "home").exists():
        shutil.copytree("~/pi195/home", pw / "home", symlinks=True)  # licensed PI 1.9.5 home
    jobs = []
    for s in seeds:
        for t in TARGETS:
            src, isha, cp, esha = engine_input(t, s)
            n = f"{t}_{s}"; shutil.copy(cp, pw / f"{n}.fits")
            for a in PINS["grids"]["mldenoise"]:
                st = f"a{a:.2f}"
                if (t, s, "mldenoise", st) not in dk: jobs.append((n, t, s, "mldenoise", st, a, isha, esha))
            if (t, s, "tgvdenoise", "default") not in dk: jobs.append((n, t, s, "tgvdenoise", "default", None, isha, esha))
    if not jobs: return
    spec = [{"n": j[0], "arm": j[3], "st": j[4], "a": j[5]} for j in jobs]
    js = ('var log=[];function L(s){log.push(s);File.writeTextFile("/work/pi_run.txt",log.join("\\n")+"\\n");}\n'
          f'var J={json.dumps(spec)};\n'
          'for(var i=0;i<J.length;i++){var j=J[i];var tag=j.n+" "+j.arm+" "+j.st;\n'
          ' try{var w=ImageWindow.open("/work/"+j.n+".fits")[0];var P;\n'
          '  if(j.arm=="mldenoise"){P=new MLDenoise;P.modelPath="/model/MLDenoise_v42.xmlm";P.amount=j.a;P.precision=MLDenoise.prototype.Precision_High;P.backend=MLDenoise.prototype.Backend_Auto;}\n'
          '  else{P=new TGVDenoise;}\n'
          '  var t0=Date.now();var ok=P.executeOn(w.mainView);w.saveAs("/work/out_"+j.n+"_"+j.arm+"_"+j.st+".fits",false,false,false,false);w.forceClose();\n'
          '  L("JOB "+tag+" ok="+ok+" s="+((Date.now()-t0)/1000));}catch(e){L("JOB "+tag+" ERR "+e.message);}}\n'
          'L("ALL DONE");\n')
    (pw / "run.js").write_text(js); shutil.copy(pw / "run.js", ES / "scripts" / "pi_run_last.js")
    (pw / "pi_run.txt").unlink(missing_ok=True)
    cmd = ["timeout", "36000", "docker", "run", "--rm", "-i", "--init", "--network", "none", "--cpus", "4", "--memory", "16g", "--memory-swap", "16g",
           "-e", "LANG=C.UTF-8", "--tmpfs", "/tmp", "-v", "~/pi195/app/PixInsight:/opt/PixInsight:ro", "-v", f"{pw}/home:/home/pi",
           "-v", f"{pw}:/work", "-v", "<archive>/models:/model:ro", "nova-pi-runtime:1.9.5", "bash", "-c",
           'xvfb-run -a --server-args="-screen 0 1280x1024x24" /opt/PixInsight/bin/PixInsight.sh -n --automation-mode -r=/work/run.js --force-exit']
    # Poll the PI log while it runs so rows are appended as each job finishes.
    proc = subprocess.Popen(cmd, stdout=open(ES / "pi_docker.log", "a"), stderr=subprocess.STDOUT)
    seen = set()

    def harvest():
        log = (pw / "pi_run.txt").read_text() if (pw / "pi_run.txt").exists() else ""
        for n, t, s, arm, st, a, isha, esha in jobs:
            key = (t, s, arm, st)
            if key in seen: continue
            m = re.search(rf"JOB {re.escape(n)} {arm} {st} (ok=(\w+) s=([\d.]+)|ERR (.*))", log)
            if not m: continue
            f = pw / f"out_{n}_{arm}_{st}.fits"; o = outpath(t, s, arm, st)
            ok = bool(m.group(2) == "true" and f.exists())
            if ok: shutil.move(str(f), o)
            rec("pi", t, s, arm, st, ok, float(m.group(3) or 0), isha, esha, o, "" if ok else (m.group(4) or "see pi_run.txt"))
            seen.add(key)
    while proc.poll() is None:
        time.sleep(20); harvest()
    harvest()
    shutil.copy(pw / "pi_run.txt", ES / "pi_run.txt")


if __name__ == "__main__":
    unit = sys.argv[1]
    seeds = sys.argv[2:] or ["S2", "S3", "S1"]
    {"native": unit_native, "pi": unit_pi, "prism": unit_prism, "cc": unit_cc}[unit](seeds)
    print("UNIT DONE", unit, seeds, flush=True)
