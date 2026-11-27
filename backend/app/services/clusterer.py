import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.cluster import KMeans

from app.services.routing import haversine_distance


def _poi_quality_key(poi: Dict[str, Any]) -> float:
    return float(poi.get("ai_score") or (float(poi.get("rating") or 4.0) * 2.0))


def cluster_pois_by_day(
    pois: List[Dict[str, Any]],
    num_days: int,
    max_per_day: Optional[int] = None,
    seed: int = 42,
) -> Dict[int, List[Dict[str, Any]]]:
    """
    Capacity-Balanced Geographic Clustering for Multi-Day Trips.

    Groups candidate POIs by spatial proximity while guaranteeing balanced
    day capacities (max_size - min_size <= 1 across all days) so no day is
    starved or overloaded compared to naive K-Means.

    Returns:
        Dict mapping day_index (0 .. num_days - 1) -> list of unique POIs.
    """
    if num_days <= 0:
        return {}
    if not pois:
        return {d: [] for d in range(num_days)}

    # Deduplicate input POIs by id while preserving order
    unique_pois: List[Dict[str, Any]] = []
    seen_ids = set()
    for p in pois:
        pid = p.get("id")
        if pid is not None:
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
        unique_pois.append(p)

    n = len(unique_pois)

    if num_days == 1:
        ordered = sorted(unique_pois, key=_poi_quality_key, reverse=True)
        return {0: ordered[:max_per_day] if max_per_day else ordered}

    if n <= num_days:
        ordered = sorted(unique_pois, key=_poi_quality_key, reverse=True)
        clusters = {d: [] for d in range(num_days)}
        for idx, poi in enumerate(ordered):
            clusters[idx].append(poi)
        return clusters

    # Compute exact balanced capacities: each cluster gets floor(n/D) or ceil(n/D)
    base_cap = n // num_days
    remainder = n % num_days
    target_caps = [base_cap + (1 if d < remainder else 0) for d in range(num_days)]

    # Run K-Means to find geographic centroids
    coords = np.array(
        [[float(p["latitude"]), float(p["longitude"])] for p in unique_pois],
        dtype=float,
    )
    # Guard against identical coordinates (zero variance)
    unique_coord_count = len(np.unique(coords, axis=0))
    if unique_coord_count < num_days:
        ordered = sorted(unique_pois, key=_poi_quality_key, reverse=True)
        clusters = {d: [] for d in range(num_days)}
        for idx, poi in enumerate(ordered):
            clusters[idx % num_days].append(poi)
        if max_per_day:
            clusters = {d: items[:max_per_day] for d, items in clusters.items()}
        return clusters

    kmeans = KMeans(n_clusters=num_days, random_state=seed, n_init=10)
    kmeans.fit(coords)
    centers = kmeans.cluster_centers_  # shape: (num_days, 2)

    # Order centroids geographically (nearest-neighbor walk from northernmost/first centroid)
    center_order = _order_centroids_geographically(centers)
    centers = centers[center_order]

    # Distance matrix (km) from each POI to each centroid
    dist_mat = np.zeros((n, num_days), dtype=float)
    for i in range(n):
        p_coord = (float(coords[i, 0]), float(coords[i, 1]))
        for d in range(num_days):
            c_coord = (float(centers[d, 0]), float(centers[d, 1]))
            dist_mat[i, d] = haversine_distance(p_coord, c_coord)

    # Regret-based capacity-constrained assignment:
    # POIs with the largest gap between 2nd-nearest and nearest centroid get priority.
    sorted_dists = np.sort(dist_mat, axis=1)
    regrets = sorted_dists[:, 1] - sorted_dists[:, 0]
    assign_order = np.argsort(-regrets)

    assignment = np.full(n, -1, dtype=int)
    counts = [0] * num_days

    for idx in assign_order:
        pref_clusters = np.argsort(dist_mat[idx])
        for c in pref_clusters:
            c_int = int(c)
            if counts[c_int] < target_caps[c_int]:
                assignment[idx] = c_int
                counts[c_int] += 1
                break

    # Local 2-swap refinement to strictly reduce total POI-to-centroid distance
    # while preserving exact balanced cluster sizes.
    for _ in range(30):
        improved = False
        for i in range(n):
            ci = int(assignment[i])
            for j in range(i + 1, n):
                cj = int(assignment[j])
                if ci == cj:
                    continue
                before = dist_mat[i, ci] + dist_mat[j, cj]
                after = dist_mat[i, cj] + dist_mat[j, ci]
                if after + 1e-6 < before:
                    assignment[i] = cj
                    assignment[j] = ci
                    ci = cj
                    improved = True
        if not improved:
            break

    clusters: Dict[int, List[Dict[str, Any]]] = {d: [] for d in range(num_days)}
    for idx, poi in enumerate(unique_pois):
        clusters[int(assignment[idx])].append(poi)

    for d in clusters:
        clusters[d].sort(key=_poi_quality_key, reverse=True)
        if max_per_day is not None and max_per_day > 0:
            clusters[d] = clusters[d][:max_per_day]

    return clusters


def _order_centroids_geographically(centers: np.ndarray) -> List[int]:
    """Order cluster centroids into a smooth geographic chain so consecutive days are nearby."""
    k = len(centers)
    if k <= 2:
        return list(range(k))
    start = int(np.argmin(centers[:, 0] + centers[:, 1]))
    visited = [start]
    remaining = set(range(k)) - {start}
    while remaining:
        last = visited[-1]
        last_coord = (float(centers[last, 0]), float(centers[last, 1]))
        nxt = min(
            remaining,
            key=lambda idx: haversine_distance(
                last_coord, (float(centers[idx, 0]), float(centers[idx, 1]))
            ),
        )
        visited.append(nxt)
        remaining.remove(nxt)
    return visited
