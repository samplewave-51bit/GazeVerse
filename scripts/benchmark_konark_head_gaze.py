"""
Benchmark Suite: Naive Head-Ray Baseline vs. Probabilistic Volumetric Cone (PVRC)
Over Konark Sun Temple (UNESCO World Heritage Site #242)

Evaluates:
1. Target Selection Accuracy (%) under physiological head jitter (0.5°, 1.5°, 2.5°, 3.5°).
2. Flicker Rate (target switching count during continuous intention).
3. Retrieval Precision of the ASI/UNESCO Heritage RAG Knowledge Dossier.
4. Robustness against off-axis micro-movements.
"""

import os
import sys
import json
import math
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from scripts.gaze_head_resolvers import HeadGazeBaseline, ProbabilisticVolumetricRayConeResolver
from scripts.heritage_rag import HeritageRAG

SEMANTICS_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "semantics", "konark_sun_temple_regions.json")


def load_konark_regions():
    with open(SEMANTICS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def add_head_jitter(ideal_dir: np.ndarray, jitter_std_deg: float) -> np.ndarray:
    """
    Simulates natural human head postural tremor and micro-vestibular sway
    modeled as angular Gaussian noise around the intended look direction.
    """
    sigma_rad = math.radians(jitter_std_deg)
    rand_v = np.random.randn(3).astype(np.float32)
    perp = np.cross(ideal_dir, rand_v)
    norm = np.linalg.norm(perp)
    if norm < 1e-6:
        perp = np.cross(ideal_dir, np.array([1, 0, 0], dtype=np.float32))
        norm = np.linalg.norm(perp)
    perp /= norm

    angle_noise = np.random.normal(0.0, sigma_rad)
    cos_a = math.cos(angle_noise)
    sin_a = math.sin(angle_noise)
    perturbed_dir = ideal_dir * cos_a + np.cross(perp, ideal_dir) * sin_a
    return perturbed_dir / np.linalg.norm(perturbed_dir)


def get_vantage_points(reg: dict):
    """
    Returns realistic vantage viewpoints where a visitor naturally stands to inspect
    this specific architectural part without direct occlusions.
    """
    bmin = np.array(reg["bounds_min"], dtype=np.float32)
    bmax = np.array(reg["bounds_max"], dtype=np.float32)
    center = 0.5 * (bmin + bmax)
    rid = reg["id"]

    if rid == "konark_chariot_plinth_wheels":
        # Flank viewpoints (north and south sides where the 24 wheels are displayed)
        return [
            np.array([1.2, 0.25, -0.2], dtype=np.float32),
            np.array([-1.2, 0.25, -0.2], dtype=np.float32),
            np.array([1.1, 0.25, 0.2], dtype=np.float32),
            np.array([-1.1, 0.25, 0.2], dtype=np.float32),
        ]
    elif rid == "konark_eastern_sopana_horses":
        # In front of the eastern stairs looking up
        return [
            np.array([0.0, 0.15, 1.4], dtype=np.float32),
            np.array([0.4, 0.15, 1.3], dtype=np.float32),
            np.array([-0.4, 0.15, 1.3], dtype=np.float32),
        ]
    elif rid == "konark_natya_mandapa":
        # Elevated platform / ground view of dance hall
        return [
            np.array([0.6, 0.35, 0.5], dtype=np.float32),
            np.array([-0.6, 0.35, 0.5], dtype=np.float32),
            np.array([0.0, 0.35, 1.1], dtype=np.float32),
        ]
    elif rid in ["konark_jagamohana_bada", "konark_jagamohana_pyramid", "konark_jagamohana_mastaka"]:
        # Side and front courtyard perspectives
        return [
            np.array([1.2, 0.35, 0.2], dtype=np.float32),
            np.array([-1.2, 0.35, 0.2], dtype=np.float32),
            np.array([0.8, 0.45, 0.8], dtype=np.float32),
        ]
    else:  # Sanctum rekha deula & crown
        # Rear and side viewpoints
        return [
            np.array([0.0, 0.40, -1.6], dtype=np.float32),
            np.array([1.3, 0.45, -0.7], dtype=np.float32),
            np.array([-1.3, 0.45, -0.7], dtype=np.float32),
        ]


def run_konark_benchmark(num_trials_per_part=30, time_steps_per_trial=20):
    regions = load_konark_regions()
    rag = HeritageRAG()
    baseline = HeadGazeBaseline(regions)
    pvrc = ProbabilisticVolumetricRayConeResolver(regions, cone_half_angle_deg=3.5, history_decay=0.55)

    jitter_levels = [0.5, 1.5, 2.5, 3.5]
    results = {}

    print("=======================================================================")
    print("   KONARK SUN TEMPLE HEAD-GAZE BENCHMARK: BASELINE vs. PVRC (OURS)    ")
    print("=======================================================================\n")

    for jitter in jitter_levels:
        baseline_correct = 0
        baseline_flickers = 0
        baseline_rag_hits = 0

        pvrc_correct = 0
        pvrc_flickers = 0
        pvrc_rag_hits = 0

        total_trials = 0

        for reg in regions:
            target_id = reg["id"]
            b_min = np.array(reg["bounds_min"], dtype=np.float32)
            b_max = np.array(reg["bounds_max"], dtype=np.float32)
            target_center = 0.5 * (b_min + b_max)
            vantages = get_vantage_points(reg)

            for trial_idx in range(num_trials_per_part):
                total_trials += 1
                standpoint = vantages[trial_idx % len(vantages)]
                ideal_vector = target_center - standpoint
                ideal_dir = ideal_vector / np.linalg.norm(ideal_vector)

                pvrc.reset_dwell()
                prev_baseline_hit = None
                prev_pvrc_hit = None

                trial_baseline_hits = []
                trial_pvrc_hits = []

                for t in range(time_steps_per_trial):
                    head_dir = add_head_jitter(ideal_dir, jitter_std_deg=jitter)

                    # 1. Baseline
                    b_hit, _ = baseline.resolve(standpoint, head_dir)
                    b_id = b_hit["id"] if b_hit else None
                    trial_baseline_hits.append(b_id)
                    if prev_baseline_hit is not None and b_id != prev_baseline_hit:
                        baseline_flickers += 1
                    prev_baseline_hit = b_id

                    # 2. PVRC (Ours)
                    p_hit, _, _ = pvrc.resolve(standpoint, head_dir, dt=0.016)
                    p_id = p_hit["id"] if p_hit else None
                    trial_pvrc_hits.append(p_id)
                    if prev_pvrc_hit is not None and p_id != prev_pvrc_hit and p_id is not None:
                        pvrc_flickers += 1
                    prev_pvrc_hit = p_id

                final_b_id = trial_baseline_hits[-1]
                final_p_id = trial_pvrc_hits[-1]

                if final_b_id == target_id:
                    baseline_correct += 1
                    rag_res = rag.query("konark_sun_temple", final_b_id, "What does this part signify?")
                    if rag_res["success"]:
                        baseline_rag_hits += 1

                if final_p_id == target_id:
                    pvrc_correct += 1
                    rag_res = rag.query("konark_sun_temple", final_p_id, "What does this part signify?")
                    if rag_res["success"]:
                        pvrc_rag_hits += 1

        b_acc = (baseline_correct / total_trials) * 100.0
        p_acc = (pvrc_correct / total_trials) * 100.0
        b_flk = baseline_flickers / total_trials
        p_flk = pvrc_flickers / total_trials
        b_rag_acc = (baseline_rag_hits / total_trials) * 100.0
        p_rag_acc = (pvrc_rag_hits / total_trials) * 100.0

        results[jitter] = {
            "baseline_accuracy": round(b_acc, 2),
            "pvrc_accuracy": round(p_acc, 2),
            "accuracy_delta": round(p_acc - b_acc, 2),
            "baseline_flicker_rate": round(b_flk, 2),
            "pvrc_flicker_rate": round(p_flk, 2),
            "flicker_reduction_pct": round(((b_flk - p_flk) / max(1e-4, b_flk)) * 100.0, 1),
            "baseline_rag_acc": round(b_rag_acc, 2),
            "pvrc_rag_acc": round(p_rag_acc, 2),
        }

        print(f"--- Jitter Level: {jitter}° std (Total trials: {total_trials}) ---")
        print(f"Target Selection Accuracy : Baseline = {b_acc:5.1f}% | PVRC (Ours) = {p_acc:5.1f}% (Δ +{p_acc-b_acc:4.1f}%)")
        print(f"Flicker Transitions / Trial: Baseline = {b_flk:5.2f}  | PVRC (Ours) = {p_flk:5.2f} (Reduced by {((b_flk - p_flk)/max(1e-4, b_flk))*100:4.1f}%)")
        print(f"Grounded RAG Accuracy      : Baseline = {b_rag_acc:5.1f}% | PVRC (Ours) = {p_rag_acc:5.1f}%")
        print()

    out_path = os.path.join(os.path.dirname(__file__), "..", "data", "benchmark_konark_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(f"[Done] Detailed benchmark data saved to: {out_path}")
    return results


if __name__ == "__main__":
    np.random.seed(42)
    run_konark_benchmark()
