from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from bms_stats_toolkit.tools._validation import effective_max_rows

MAX_OBSERVATIONS = 10_000
MAX_DESIGN_COLUMNS = 32
MAX_CATEGORICAL_FACTORS = 8
MAX_LEVELS_PER_FACTOR = 100
MAX_CONTRAST_COLUMNS = 31


@dataclass(frozen=True, slots=True)
class DesignColumn:
    column_id: str
    label: str
    kind: str
    source_predictors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CategoricalEncoding:
    predictor: str
    levels: tuple[str, ...]
    reference_level: str
    coding: str = "treatment"


@dataclass(frozen=True, slots=True)
class DesignMatrix:
    matrix: NDArray[np.float64]
    columns: tuple[DesignColumn, ...]
    categorical_encodings: tuple[CategoricalEncoding, ...]
    include_intercept: bool

    @property
    def column_ids(self) -> tuple[str, ...]:
        return tuple(column.column_id for column in self.columns)


def _validated_keys(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object],
    *,
    block_name: str,
    n_rows: int,
) -> tuple[str, ...]:
    if isinstance(rows, Mapping):
        if not rows:
            return ()
        keys = set(rows.keys())
        if any(not isinstance(key, str) or not key for key in keys):
            raise ValueError(
                f"{block_name} must contain nonempty string predictor names"
            )
        for col in rows.values():
            if (
                isinstance(col, (str, bytes))
                or not hasattr(col, "__len__")
                or len(col) != n_rows
            ):
                raise ValueError(f"{block_name} rows must match response length")
        return tuple(sorted(keys))
    if len(rows) != n_rows:
        raise ValueError(f"{block_name} rows must match response length")
    if not rows:
        return ()
    first_keys = set(rows[0])
    if not first_keys or any(not isinstance(key, str) or not key for key in first_keys):
        raise ValueError(f"{block_name} must contain nonempty string predictor names")
    for row in rows:
        if set(row) != first_keys:
            raise ValueError(f"all {block_name} rows must contain identical keys")
    return tuple(sorted(first_keys))


def _numeric_arrays(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object], names: tuple[str, ...]
) -> dict[str, NDArray[np.float64]]:
    arrays: dict[str, NDArray[np.float64]] = {}
    is_columnar = isinstance(rows, Mapping)
    for name in names:
        if is_columnar:
            col = rows[name]
            if isinstance(col, np.ndarray):
                if col.dtype == np.bool_:
                    raise ValueError(
                        f"numeric predictor {name!r} must not contain booleans"
                    )
                if not np.issubdtype(col.dtype, np.number):
                    raise ValueError(f"numeric predictor {name!r} must contain numbers")
                values = np.asarray(col, dtype=np.float64)
            else:
                raw = tuple(col)  # type: ignore[arg-type]
                if any(isinstance(value, (bool, np.bool_)) for value in raw):
                    raise ValueError(
                        f"numeric predictor {name!r} must not contain booleans"
                    )
                try:
                    values = np.asarray(raw, dtype=float)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"numeric predictor {name!r} must contain numbers"
                    ) from exc
        else:
            raw = tuple(row[name] for row in rows)  # type: ignore[index]
            if any(isinstance(value, (bool, np.bool_)) for value in raw):
                raise ValueError(
                    f"numeric predictor {name!r} must not contain booleans"
                )
            try:
                values = np.asarray(raw, dtype=float)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"numeric predictor {name!r} must contain numbers"
                ) from exc
        if not np.all(np.isfinite(values)):
            raise ValueError(
                f"numeric predictor {name!r} must contain only finite values"
            )
        if float(np.ptp(values)) <= 0.0:
            raise ValueError(f"numeric predictor {name!r} is constant")
        arrays[name] = values.astype(np.float64, copy=False)
    return arrays


def _categorical_values(
    rows: Sequence[Mapping[str, object]] | Mapping[str, object], names: tuple[str, ...]
) -> dict[str, tuple[str, ...]]:
    values_by_name: dict[str, tuple[str, ...]] = {}
    is_columnar = isinstance(rows, Mapping)
    for name in names:
        if is_columnar:
            col = rows[name]
            raw = tuple(col.tolist()) if isinstance(col, np.ndarray) else tuple(col)  # type: ignore[arg-type]
        else:
            raw = tuple(row[name] for row in rows)  # type: ignore[index]
        if any(not isinstance(value, str) or not value for value in raw):
            raise ValueError(
                f"categorical predictor {name!r} must contain nonempty strings"
            )
        values_by_name[name] = raw  # type: ignore[assignment]
    return values_by_name


def _ordered_levels(
    values: tuple[str, ...],
    *,
    predictor: str,
    supplied: Mapping[str, Sequence[str]],
) -> tuple[str, ...]:
    observed = tuple(dict.fromkeys(values))
    if not 2 <= len(observed) <= MAX_LEVELS_PER_FACTOR:
        raise ValueError(
            f"categorical predictor {predictor!r} must have 2 to "
            f"{MAX_LEVELS_PER_FACTOR} observed levels"
        )
    if predictor not in supplied:
        return observed
    requested = tuple(supplied[predictor])
    if len(set(requested)) != len(requested) or set(requested) != set(observed):
        raise ValueError(
            f"level order for {predictor!r} must contain each observed level exactly once"
        )
    return requested


def _validate_option_keys(
    options: Mapping[str, object], *, categorical_names: tuple[str, ...], name: str
) -> None:
    unknown = set(options) - set(categorical_names)
    if unknown:
        raise ValueError(
            f"{name} contains unknown categorical predictors: {sorted(unknown)}"
        )


def build_design_matrix(
    *,
    n_rows: int,
    numeric_predictors: Sequence[Mapping[str, object]]
    | Mapping[str, object]
    | None = None,
    categorical_predictors: Sequence[Mapping[str, object]]
    | Mapping[str, object]
    | None = None,
    interactions: Sequence[Sequence[str]] = (),
    include_intercept: bool = True,
    level_orders: Mapping[str, Sequence[str]] | None = None,
    reference_levels: Mapping[str, str] | None = None,
    require_predictor: bool = True,
) -> DesignMatrix:
    """Build a bounded treatment-coded matrix without formula or expression evaluation."""
    if isinstance(n_rows, bool) or not isinstance(n_rows, int):
        raise ValueError("n_rows must be an integer")
    max_obs = effective_max_rows(MAX_OBSERVATIONS)
    if not 1 <= n_rows <= max_obs:
        raise ValueError(f"n_rows must be between 1 and {max_obs}")
    if not isinstance(include_intercept, bool):
        raise ValueError("include_intercept must be boolean")

    numeric_rows: Sequence[Mapping[str, object]] | Mapping[str, object] = (
        numeric_predictors
        if isinstance(numeric_predictors, Mapping)
        else (tuple(numeric_predictors) if numeric_predictors is not None else ())
    )
    categorical_rows: Sequence[Mapping[str, object]] | Mapping[str, object] = (
        categorical_predictors
        if isinstance(categorical_predictors, Mapping)
        else (
            tuple(categorical_predictors) if categorical_predictors is not None else ()
        )
    )
    numeric_names = (
        _validated_keys(numeric_rows, block_name="numeric predictor", n_rows=n_rows)
        if numeric_predictors is not None
        else ()
    )
    categorical_names = (
        _validated_keys(
            categorical_rows, block_name="categorical predictor", n_rows=n_rows
        )
        if categorical_predictors is not None
        else ()
    )
    if require_predictor and not numeric_names and not categorical_names:
        raise ValueError("at least one numeric or categorical predictor is required")
    overlapping = set(numeric_names) & set(categorical_names)
    if overlapping:
        raise ValueError(
            f"predictor names cannot be both numeric and categorical: {sorted(overlapping)}"
        )
    if len(categorical_names) > MAX_CATEGORICAL_FACTORS:
        raise ValueError(
            f"at most {MAX_CATEGORICAL_FACTORS} categorical predictors are allowed"
        )

    numeric_arrays = _numeric_arrays(numeric_rows, numeric_names)
    categorical_values = _categorical_values(categorical_rows, categorical_names)
    supplied_orders = level_orders or {}
    supplied_references = reference_levels or {}
    _validate_option_keys(
        supplied_orders, categorical_names=categorical_names, name="level_orders"
    )
    _validate_option_keys(
        supplied_references,
        categorical_names=categorical_names,
        name="reference_levels",
    )

    arrays: list[NDArray[np.float64]] = []
    columns: list[DesignColumn] = []
    if include_intercept:
        arrays.append(np.ones(n_rows, dtype=float))
        columns.append(
            DesignColumn(
                column_id="intercept",
                label="Intercept",
                kind="intercept",
                source_predictors=(),
            )
        )

    encoded_by_predictor: dict[str, list[tuple[NDArray[np.float64], DesignColumn]]] = {}
    for name in numeric_names:
        column = DesignColumn(
            column_id=f"numeric:{name}",
            label=name,
            kind="numeric",
            source_predictors=(name,),
        )
        arrays.append(numeric_arrays[name])
        columns.append(column)
        encoded_by_predictor[name] = [(numeric_arrays[name], column)]

    encodings: list[CategoricalEncoding] = []
    contrast_count = 0
    for name in categorical_names:
        levels = _ordered_levels(
            categorical_values[name], predictor=name, supplied=supplied_orders
        )
        reference = supplied_references.get(name, levels[0])
        if reference not in levels:
            raise ValueError(
                f"reference level {reference!r} is not observed for predictor {name!r}"
            )
        encodings.append(
            CategoricalEncoding(
                predictor=name, levels=levels, reference_level=reference
            )
        )
        encoded_by_predictor[name] = []
        for level in levels:
            if level == reference:
                continue
            values = np.asarray(
                [1.0 if value == level else 0.0 for value in categorical_values[name]],
                dtype=float,
            )
            column = DesignColumn(
                column_id=f"categorical:{name}[{level}]",
                label=f"{name}[{level} vs {reference}]",
                kind="categorical_contrast",
                source_predictors=(name,),
            )
            arrays.append(values)
            columns.append(column)
            encoded_by_predictor[name].append((values, column))
            contrast_count += 1
    if contrast_count > MAX_CONTRAST_COLUMNS:
        raise ValueError(
            f"categorical predictors generate more than {MAX_CONTRAST_COLUMNS} "
            "contrast columns"
        )

    declared_names = set(numeric_names) | set(categorical_names)
    seen_interactions: set[frozenset[str]] = set()
    for raw_pair in interactions:
        pair = tuple(raw_pair)
        if len(pair) != 2 or any(not isinstance(term, str) for term in pair):
            raise ValueError(
                "each interaction must contain exactly two predictor names"
            )
        first, second = pair
        if first == second:
            raise ValueError("interaction terms must reference two distinct predictors")
        if first not in declared_names or second not in declared_names:
            raise ValueError("interaction references an unknown predictor")
        identity = frozenset(pair)
        if identity in seen_interactions:
            raise ValueError("duplicate interactions are not allowed")
        seen_interactions.add(identity)
        for first_values, first_column in encoded_by_predictor[first]:
            for second_values, second_column in encoded_by_predictor[second]:
                values = first_values * second_values
                column = DesignColumn(
                    column_id=(
                        f"interaction:{first_column.column_id}*"
                        f"{second_column.column_id}"
                    ),
                    label=f"{first_column.label} × {second_column.label}",
                    kind="interaction",
                    source_predictors=(first, second),
                )
                arrays.append(values)
                columns.append(column)

    if not arrays:
        raise ValueError("design matrix must contain at least one column")
    if len(arrays) > MAX_DESIGN_COLUMNS:
        raise ValueError(
            f"design matrix cannot exceed {MAX_DESIGN_COLUMNS} generated columns"
        )
    for values, column in zip(arrays, columns, strict=True):
        if column.kind != "intercept" and float(np.ptp(values)) <= 0.0:
            raise ValueError(
                f"generated design column {column.column_id!r} is constant"
            )
    matrix = np.column_stack(arrays).astype(np.float64, copy=False)
    return DesignMatrix(
        matrix=matrix,
        columns=tuple(columns),
        categorical_encodings=tuple(encodings),
        include_intercept=include_intercept,
    )
