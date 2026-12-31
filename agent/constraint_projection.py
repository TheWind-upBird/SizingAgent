import itertools

import numpy as np


def bounded_projection(
    base, response_columns, *, curvature=0.2, upper=None, constraint_penalty=0.0, preserve_met=False
):
    base, columns = np.asarray(base), np.asarray(response_columns)
    dimension = columns.shape[1]
    if dimension not in (1, 2) or not np.isfinite(base).all() or not np.isfinite(columns).all():
        return None
    upper = np.ones(dimension) if upper is None else np.asarray(upper)
    safe = columns - curvature * np.abs(columns)

    def risk(margins):
        return float(
            np.maximum(0, -margins).sum()
            + constraint_penalty * np.maximum(0, -margins[base >= 0]).sum()
        )

    if dimension == 1:
        vertices = [np.array([0.0]), upper.copy()]
        for coefficient, value in zip(safe[:, 0], base):
            if abs(coefficient) > 1e-12:
                root = -value / coefficient
                if 0 <= root <= upper[0]:
                    vertices.append(np.array([root]))
    else:
        lines = [
            (np.array([1.0, 0.0]), 0.0),
            (np.array([1.0, 0.0]), upper[0]),
            (np.array([0.0, 1.0]), 0.0),
            (np.array([0.0, 1.0]), upper[1]),
        ]
        lines += [(row, -value) for row, value in zip(safe, base) if np.linalg.norm(row) > 1e-12]
        vertices = []
        for left, right in itertools.combinations(lines, 2):
            matrix = np.array([left[0], right[0]])
            if abs(np.linalg.det(matrix)) < 1e-12:
                continue
            point = np.linalg.solve(matrix, [left[1], right[1]])
            if np.all(point >= -1e-8) and np.all(point <= upper + 1e-8):
                vertices.append(np.clip(point, 0, upper))
    if preserve_met:
        vertices = [w for w in vertices if np.all((base + safe @ w)[base >= 0] >= -1e-9)]
        if not vertices:
            return None
    feasible = [w for w in vertices if np.all(base + safe @ w >= -1e-9)]
    if feasible:
        weights = np.mean(feasible, axis=0)
    else:
        weights = min(
            vertices,
            key=lambda w: (risk(base + safe @ w), risk(base + columns @ w), float(np.sum(w))),
        )
    prediction = base + columns @ weights
    return {
        "weights": weights.tolist(),
        "predicted_margins": prediction.tolist(),
        "predicted_violation": float(np.maximum(0, -prediction).sum()),
        "predicted_risk": risk(prediction),
        "robust_risk": risk(base + safe @ weights),
        "robust_feasible": bool(feasible),
    }
