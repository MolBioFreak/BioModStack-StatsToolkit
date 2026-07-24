from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyDOE3


SUPPORTED_DESIGNS = frozenset(
    {
        "full_factorial",
        "fractional_factorial",
        "central_composite",
        "box_behnken",
        "plackett_burman",
    }
)
MAX_CENTER_POINTS = 100


@dataclass(frozen=True, slots=True)
class DesignResult:
    design_type: str
    method: str
    factor_names: tuple[str, ...]
    matrix: tuple[tuple[float, ...], ...]
    requested_center_points: int
    method_version: str = "1.0.0"

    @property
    def n_runs(self) -> int:
        return len(self.matrix)

    @property
    def n_factors(self) -> int:
        return len(self.factor_names)


def _append_centers(
    matrix: np.ndarray, center_points: int, n_factors: int
) -> np.ndarray:
    if center_points == 0:
        return matrix
    return np.vstack((matrix, np.zeros((center_points, n_factors), dtype=float)))


def generate_design(
    design_type: str,
    *,
    n_factors: int,
    center_points: int = 0,
) -> DesignResult:
    if not isinstance(design_type, str) or design_type not in SUPPORTED_DESIGNS:
        raise ValueError(f"design_type must be one of {sorted(SUPPORTED_DESIGNS)}")
    if (
        isinstance(n_factors, bool)
        or not isinstance(n_factors, int)
        or not 1 <= n_factors <= 8
    ):
        raise ValueError("n_factors must be between 1 and 8")
    if (
        isinstance(center_points, bool)
        or not isinstance(center_points, int)
        or not 0 <= center_points <= MAX_CENTER_POINTS
    ):
        raise ValueError(
            f"center_points must be a non-negative integer at most {MAX_CENTER_POINTS}"
        )

    if design_type == "central_composite":
        if n_factors < 2:
            raise ValueError("central_composite requires at least two factors")
        matrix = pyDOE3.ccdesign(
            n_factors,
            center=(center_points, center_points),
            alpha="orthogonal",
            face="circumscribed",
        )
        method = "pydoe3_ccdesign_orthogonal_circumscribed"
    elif design_type == "box_behnken":
        if n_factors < 3:
            raise ValueError("box_behnken requires at least three factors")
        matrix = pyDOE3.bbdesign(n_factors, center=center_points)
        method = "pydoe3_bbdesign"
    elif design_type == "plackett_burman":
        matrix = _append_centers(
            np.asarray(pyDOE3.pbdesign(n_factors), dtype=float),
            center_points,
            n_factors,
        )
        method = "pydoe3_pbdesign"
    elif design_type == "fractional_factorial":
        if n_factors < 3:
            raise ValueError("fractional_factorial requires at least three factors")
        base = np.asarray(pyDOE3.ff2n(n_factors - 1), dtype=float)
        generated = np.column_stack((base, np.prod(base, axis=1)))
        matrix = _append_centers(generated, center_points, n_factors)
        method = "pydoe3_ff2n_product_generator"
    else:
        matrix = _append_centers(
            np.asarray(pyDOE3.ff2n(n_factors), dtype=float),
            center_points,
            n_factors,
        )
        method = "pydoe3_ff2n"

    rows = tuple(
        tuple(float(value) for value in row)
        for row in np.asarray(matrix, dtype=float).tolist()
    )
    return DesignResult(
        design_type=design_type,
        method=method,
        factor_names=tuple(f"X{index + 1}" for index in range(n_factors)),
        matrix=rows,
        requested_center_points=center_points,
    )
