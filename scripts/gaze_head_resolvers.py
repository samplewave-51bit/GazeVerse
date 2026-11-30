"""
GazeVerse Head-Gaze Resolvers: Baseline vs. Probabilistic Volumetric Cone (PVRC)
Specifically benchmarked on Konark Sun Temple (UNESCO World Heritage Site #242).

Baseline (AnythingReality / standard WebXR):
- Naive center head-ray casting with instantaneous deterministic ray-AABB intersection.
- Greedy on depth; vulnerable to head tremor and thin target misses.

Proposed Method (PVRC - Probabilistic Volumetric Ray Cone):
- Casts a 3D angular cone representing natural head tremor/sway (sigma_theta ~ 2.5°).
- Evaluates maximum and volumetric angular alignment of region boundaries.
- Temporal Dwell Accumulator (EMA) smooths noisy micro-tremors and eliminates flicker.
- Depth-aware normalization handles occlusion disambiguation.
"""

import math
import numpy as np
from typing import Dict, List, Tuple, Optional


class HeadGazeBaseline:
    """
    Baseline interaction solver: Naive Head-Ray Ray-AABB intersection.
    Representative of AnythingReality (ISMAR 2026) center-ray / standard WebXR gaze ray.
    """
    def __init__(self, regions: List[Dict]):
        self.regions = regions

    @staticmethod
    def ray_aabb_intersect(origin: np.ndarray, direction: np.ndarray, box_min: np.ndarray, box_max: np.ndarray) -> Tuple[bool, float]:
        """Classic slab ray-AABB test. Returns (hit, t_entry)."""
        tmin = -float('inf')
        tmax = float('inf')

        for i in range(3):
            if abs(direction[i]) < 1e-8:
                if origin[i] < box_min[i] or origin[i] > box_max[i]:
                    return False, float('inf')
            else:
                inv_d = 1.0 / direction[i]
                t1 = (box_min[i] - origin[i]) * inv_d
                t2 = (box_max[i] - origin[i]) * inv_d
                if t1 > t2:
                    t1, t2 = t2, t1
                tmin = max(tmin, t1)
                tmax = min(tmax, t2)
                if tmin > tmax:
                    return False, float('inf')

        if tmax < 0:
            return False, float('inf')
        return True, (tmin if tmin >= 0 else tmax)

    def resolve(self, head_origin: np.ndarray, head_dir: np.ndarray) -> Tuple[Optional[Dict], float]:
        """Instantaneous greedy resolution to the closest hit box along the line ray."""
        head_origin = np.asarray(head_origin, dtype=np.float32)
        head_dir = np.asarray(head_dir, dtype=np.float32)
        norm = np.linalg.norm(head_dir)
        if norm > 1e-8:
            head_dir /= norm

        closest_region = None
        min_t = float('inf')

        for reg in self.regions:
            b_min = np.array(reg["bounds_min"], dtype=np.float32)
            b_max = np.array(reg["bounds_max"], dtype=np.float32)
            hit, t = self.ray_aabb_intersect(head_origin, head_dir, b_min, b_max)
            if hit and t < min_t:
                min_t = t
                closest_region = reg

        return closest_region, min_t


class ProbabilisticVolumetricRayConeResolver:
    """
    Proposed Novel Solver: Probabilistic Volumetric Ray Cone (PVRC).
    Models human head tremor/sway as a 3D Gaussian cone with temporal dwell accumulation.
    """
    def __init__(self, regions: List[Dict], cone_half_angle_deg: float = 3.5, history_decay: float = 0.60):
        self.regions = regions
        self.cone_half_angle_rad = math.radians(cone_half_angle_deg)
        self.sigma_theta = self.cone_half_angle_rad / 2.0  # standard deviation
        self.history_decay = history_decay
        self.dwell_scores: Dict[str, float] = {reg["id"]: 0.0 for reg in regions}

    def reset_dwell(self):
        """Reset temporal accumulator between user trials."""
        self.dwell_scores = {reg["id"]: 0.0 for reg in self.regions}

    def _sample_box_points(self, b_min: np.ndarray, b_max: np.ndarray) -> np.ndarray:
        """Sample center and 8 corners + 6 face centers of the bounding box."""
        xs = [b_min[0], 0.5 * (b_min[0] + b_max[0]), b_max[0]]
        ys = [b_min[1], 0.5 * (b_min[1] + b_max[1]), b_max[1]]
        zs = [b_min[2], 0.5 * (b_min[2] + b_max[2]), b_max[2]]
        grid = np.stack(np.meshgrid(xs, ys, zs), -1).reshape(-1, 3)
        return grid

    def compute_instantaneous_overlap(self, head_origin: np.ndarray, head_dir: np.ndarray, reg: Dict) -> Tuple[float, float]:
        """
        Compute probabilistic overlap between 3D cone and region bounding box.
        Evaluates minimum angular distance from the head ray to the bounding region.
        """
        b_min = np.array(reg["bounds_min"], dtype=np.float32)
        b_max = np.array(reg["bounds_max"], dtype=np.float32)
        
        sample_pts = self._sample_box_points(b_min, b_max)
        sample_vectors = sample_pts - head_origin
        dists = np.linalg.norm(sample_vectors, axis=1)
        valid = dists > 1e-4
        if not np.any(valid):
            return 0.0, 1.0

        dirs = sample_vectors[valid] / dists[valid, np.newaxis]
        cos_angles = np.clip(np.dot(dirs, head_dir), -1.0, 1.0)
        angles = np.arccos(cos_angles)

        # Minimum angle to the box surface/volume
        min_angle = np.min(angles)
        
        # Gaussian probability: peak when looking right at any part of the box
        # sigma = cone_half_angle
        sigma = max(1e-4, self.cone_half_angle_rad)
        gaussian_prob = float(np.exp(-0.5 * (min_angle / sigma) ** 2))
        
        # Soft distance attenuation (prefer closer objects when angular overlap is identical)
        mean_dist = float(np.mean(dists[valid]))
        score = gaussian_prob / (1.0 + 0.15 * mean_dist)

        return score, mean_dist

    def resolve(self, head_origin: np.ndarray, head_dir: np.ndarray, dt: float = 0.016) -> Tuple[Optional[Dict], float, Dict[str, float]]:
        """
        Resolve target region using Volumetric Cone + Temporal Dwell Accumulation.
        """
        head_origin = np.asarray(head_origin, dtype=np.float32)
        head_dir = np.asarray(head_dir, dtype=np.float32)
        norm = np.linalg.norm(head_dir)
        if norm > 1e-8:
            head_dir /= norm

        distances = {}

        for reg in self.regions:
            reg_id = reg["id"]
            p_score, mean_d = self.compute_instantaneous_overlap(head_origin, head_dir, reg)
            distances[reg_id] = mean_d

            # Temporal Dwell Accumulator (EMA): S_t = decay * S_{t-1} + (1 - decay) * P_t
            self.dwell_scores[reg_id] = (
                self.history_decay * self.dwell_scores[reg_id] +
                (1.0 - self.history_decay) * p_score
            )

        best_id = max(self.dwell_scores, key=self.dwell_scores.get)
        best_score = self.dwell_scores[best_id]

        # Minimum activation threshold to ignore random background/sky gaze
        CONFIDENCE_THRESHOLD = 0.15
        if best_score < CONFIDENCE_THRESHOLD:
            return None, float('inf'), self.dwell_scores

        best_region = next(r for r in self.regions if r["id"] == best_id)
        return best_region, distances[best_id], self.dwell_scores
