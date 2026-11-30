"""Write pins.json for the #1236 equal-strength study (plan v4 A6/B3/C2). Run once, before any engine run.
Detector thresholds are pinned later in pins_detector.json (after S2 none/NXT validation, C2 freeze order)."""
import hashlib, json, sys
from pathlib import Path

ES = Path("<archive>/B2/equal-strength-20261128")
B2 = ES.parent
MASTERS = Path("<archive>/sliceC/run_20261109_151158")
REFDIR = B2 / "reference-diagnostic-support-rebound-v2"
PLAN = Path("~/SeeStar-Database/.agent-relay/artifacts/denoise-1236/equal-strength-plan-20261128/plan.md")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 24), b""):
            h.update(b)
    return h.hexdigest()


if (ES / "pins.json").exists():
    sys.exit("pins.json already exists; pins are frozen")

receipt = json.loads((MASTERS / "slice_c_receipt.json").read_text())
ref = json.loads((REFDIR / "reference_packet.json").read_text())
keymap = {"M 16": "M16", "M 51": "M51", "NGC 6888": "NGC6888"}

inputs, disjoint, geometry, affines = {}, {}, {}, {}
for tk, short in keymap.items():
    subs = receipt["targets"][tk]["subsets"]
    inputs[short] = {}
    for s in ("S1", "S2", "S3", "R", "R1", "R2"):
        f = MASTERS / f"{short}_{s}.fit"
        h = sha(f)
        assert h == subs[s]["output_sha256"], (short, s, "master hash != slice C receipt")
        inputs[short][s] = {"file": str(f), "sha256": h, "integrated_members": len(subs[s]["integrated_members"])}
    mem = {s: set(subs[s]["integrated_members"]) for s in subs}
    pairs = {}
    for a, b in (("S1", "S2"), ("S1", "S3"), ("S2", "S3"), ("S1", "R"), ("S2", "R"), ("S3", "R"), ("R1", "R2")):
        pairs[f"{a}&{b}"] = len(mem[a] & mem[b])
    pairs["R1|R2==R"] = (mem["R1"] | mem["R2"]) == mem["R"]
    disjoint[short] = pairs
    assert all(v == 0 for k, v in pairs.items() if "&" in k), (short, pairs)
    rec = ref["targets"][tk]
    geometry[short] = {"interior_sha256": rec["coverage"]["interior_sha256"], "interior_file": str(REFDIR / rec["coverage_array"]["file"]),
                       "interior_file_sha256": sha(REFDIR / rec["coverage_array"]["file"]),
                       "masks_R": {k: {"file": str(REFDIR / v["file"]), "sha256": sha(REFDIR / v["file"])} for k, v in rec["masks"]["R"]["arrays"].items()}}
    for role in ("R1", "R2"):
        if role in rec["masks"]:
            geometry[short][f"masks_{role}"] = {k: {"file": str(REFDIR / v["file"]), "sha256": sha(REFDIR / v["file"])} for k, v in rec["masks"][role]["arrays"].items()}
    affines[short] = {s: rec["photometric_maps"][s] for s in ("S1", "S2", "S3")}

eng = {
    "nxt": {"binary": "/opt/rc-astro/rc-astro", "sha256": sha("/opt/rc-astro/rc-astro"),
            "model": "~/.config/RC-Astro/NoiseXTerminator.3.1.onnx", "model_sha256": sha("~/.config/RC-Astro/NoiseXTerminator.3.1.onnx"),
            "version": "2.6.6 build 675 / NXT 3.1", "device": "cpu"},
    "graxpert": {"binary": "~/tools/graxpert/GraXpert-linux/GraXpert", "sha256": sha("~/tools/graxpert/GraXpert-linux/GraXpert"),
                 "model": "~/.local/share/GraXpert/denoise-ai-models/3.0.2/model.onnx",
                 "model_sha256": sha("~/.local/share/GraXpert/denoise-ai-models/3.0.2/model.onnx"), "gpu": False},
    "deepsnr": {"dir": "~/deepsnr/1.3.2/deepsnr_linux_1.3.2-0147_ORT_x64_cli/",
                "sha256": sha("~/deepsnr/1.3.2/deepsnr_linux_1.3.2-0147_ORT_x64_cli/deepsnr"),
                "model_v2_sha256": sha("~/deepsnr/1.3.2/deepsnr_linux_1.3.2-0147_ORT_x64_cli/DeepSNR_weights_v2.onnx"),
                "redistribution": "never copied, bundled or committed"},
    "prism": {"container": "613576a3e17b37356269560e9ca9551b8c77bed99eba7a2f4b13649c9ab023ee", "cli": "/opt/syqon/usr/bin/syqon-cli",
              "cli_host_sha256": sha("~/syqon/app/current/usr/bin/syqon-cli"), "precision": "f32 (argv-attested)",
              "scope": "all four tiers run as a user would, existing container/keyring, no new sign-in (Jeff 2026-11-26, #1391 comment; supersedes the offline qualification gate)"},
    "mldenoise": {"pi_image": "nova-pi-runtime:1.9.5", "model": "<archive>/models/MLDenoise_v42.xmlm",
                  "model_sha256": sha("<archive>/models/MLDenoise_v42.xmlm"),
                  "pi_binary_sha256": sha("~/pi195/app/PixInsight/bin/PixInsight"), "precision": "Precision_High", "backend": "Backend_Auto (container has no GPU)"},
    "tgvdenoise": {"pi_image": "nova-pi-runtime:1.9.5", "settings": "PI 1.9.5 TGVDenoise process defaults"},
    "cosmicclarity": {"entry": "nas_server.seti_astro.cc_denoise_inprocess (SASpro headless, CPU)",
                      "seti_astro_sha256": sha("~/SeeStar-Database/nas_server/seti_astro.py"),
                      "model_color_sha256": sha("~/.local/share/SASpro/runtime/py312/models/deep_denoise_color_AI4.pth")},
}

pins = {
    "study": "#1236 equal-strength linear denoise (#1452 input)",
    "plan_sha256": sha(PLAN), "plan_expected_prefix": "15e5eabe", "codex_pass_relay": 5810,
    "execution_go": "Jeff 2026-11-28: 'Run it'",
    "slice_c_receipt_sha256": sha(MASTERS / "slice_c_receipt.json"),
    "reference_packet_sha256": sha(REFDIR / "reference_packet.json"),
    "inputs": inputs, "seed_disjointness_intersections": disjoint,
    "seed_roles": {"S2": "calibration", "S3": "primary validation", "S1": "previously observed (supporting only)"},
    "engines": eng,
    "grids": {"blend_a": [round(0.05 * i, 2) for i in range(1, 21)],
              "nxt": [0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.95],
              "mldenoise": [0.30, 0.50, 0.70, 0.90, 1.00],
              "cosmicclarity": {"strength": [0.25, 0.50, 0.75, 1.00], "color_over_luma": round(0.7 / 0.9, 6),
                                "definition": "SASpro CC exposes denoise_luma/denoise_color; strength s sets luma=s, color=s*0.7/0.9 (default ratio)"},
              "graxpert": [0.25, 0.50, 0.75, 1.00]},
    "defaults": {"nxt": {"dn": 0.70}, "deepsnr": {"model": 2, "linear": True, "stride": "binary default"},
                 "prism": {"tiers": ["prism-essential", "prism-advanced", "prism-ultra", "prism-max"], "settings": "syqon-cli defaults, --domain linear --precision f32"},
                 "mldenoise": {"amount": 0.90, "precision": "Precision_High"}, "cosmicclarity": {"denoise_luma": 0.9, "denoise_color": 0.7},
                 "graxpert": {"strength": 0.50, "ai_version": "3.0.2"}, "tgvdenoise": "PI defaults"},
    "blend": {"formula": "out = a*arm + (1-a)*input, signed float32 per channel", "order": "after orientation correction, before the frozen affine",
              "endpoint": "a=1 is the arm's single default native output (defaults above)"},
    "orientation": "per output: green-channel correlation with its own input, direct vs row-reversed; recorded",
    "engine_input": "float32 copy of the frozen master (data unchanged; header rewritten); its sha256 is recorded per run",
    "geometry": {"context_halo_px": 128, "edge_exclusion_px": 64, "boundary": "no scored padding; full frame processed, interior scored",
                 "grid": "slice-C registration grid, no resampling; affine photometric only (scale*x+offset)", "targets": geometry,
                 "psf_flag": "cohort median HLR S vs R differs by > 0.10 px -> detail metrics flagged PSF-mismatched"},
    "affines": affines,
    "metrics": {"noise_band": "DoG on luminance Y=(R+G+B)/3; bands 1-2, 2-4, 4-8 px = G(s1)-G(s2) reflect truncate4; 1.4826*MAD on frozen sky&calibration support, after affine, interior only",
                "residual_r": "100*noise_band(arm)/noise_band(none, same seed)", "L0": "NXT 0.70 r(2-4 px) on S2", "levels": {"L-": 0.5, "L0": 1.0, "L+": 1.5},
                "match_tolerance_pp": 3.0, "tie_break": ["smallest |r-L0|", "weaker setting", "lexical setting"],
                "faint_error": "E_b = 100*RMS_faint(bp_b(arm)-bp_b(Rhat)) / RMS_faint(bp_b(none)-bp_b(Rhat)); per channel then RGB mean of squares; faint&evaluation masks",
                "stars": {"cohort": "sep on R green; flags 0; peak<0.5*Rmax; >=32 px from edge and inside interior; isolated: no other detection within max(8, 3*HLR)",
                          "aperture": "2.5 x cohort median R HLR", "annulus": "4-6 x aperture radius, sigma-clipped median", "baseline": "same star in the shallow input",
                          "bright_core": "peak >= 0.5*Rmax, reported separately"},
                "blotch": "radially averaged sky power 4-16 px annulus of Y, ratio to none",
                "clipping": "new pixels >= 0.98*input max or <= 0 vs input, fraction of interior"},
    "bootstrap": {"tiles_px": 64, "resamples": 2000, "seed": 1236, "stars": "paired over cohort stars, same settings",
                  "detector_counts": "C1: T=c_cand-1.5*c_NXT-2 per MP, paired tile bootstrap, counts recomputed per resampled mask area"},
    "detector_provisional": {"band": "G(2)-G(8) on Y", "k_sigma": 5.0, "ref_gate_sigma": 2.0, "min_component_px": 12, "connectivity": 8,
                             "frozen_in": "pins_detector.json after S2 validation"},
}
(ES / "pins.json").write_text(json.dumps(pins, indent=1))
print("pins.json", sha(ES / "pins.json"))
print(json.dumps(disjoint, indent=1))
