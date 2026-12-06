"""Binary logistic regression via statsmodels Logit."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
import statsmodels.api as sm
from statsmodels.tools.sm_exceptions import PerfectSeparationError

from bms_stats_toolkit.tools._validation import significance_level
from bms_stats_toolkit.tools.ranking.screening import _delong_auc_and_se


@dataclass(frozen=True, slots=True)
class LogisticRegressionResult:
    n: int
    n_features: int
    fit_intercept: bool
    converged: bool
    log_likelihood: float
    null_log_likelihood: float
    mcfadden_r_squared: float
    aic: float
    bic: float
    llr_statistic: float
    llr_p_value: float
    roc_auc: float
    coefficients: list[dict[str, Any]]
    alpha: float
    method_version: str = "1.0.0"


def logistic_regression(
    x: Sequence[Sequence[float]] | np.ndarray,
    y: Sequence[int] | np.ndarray,
    *,
    feature_names: Sequence[str] | None = None,
    fit_intercept: bool = True,
    alpha: float = 0.05,
) -> LogisticRegressionResult:
    """Fit a binary logistic regression model and return odds ratios, CIs, and fit statistics."""
    level = significance_level(alpha)
    if isinstance(x, np.ndarray):
        if x.ndim != 2 or x.shape[0] < 10:
            raise ValueError("x must have at least 10 rows")
        n, p = int(x.shape[0]), int(x.shape[1])
        if p < 1:
            raise ValueError("x must have at least 1 feature column")
        if p > 30:
            raise ValueError("x must have at most 30 feature columns")
        if n < max(10, p + 2):
            raise ValueError("x must have at least max(10, n_features + 2) rows")
        if x.dtype == np.bool_ or not np.issubdtype(x.dtype, np.number):
            raise ValueError("x entries must be finite numeric values")
        x_mat = np.asarray(x, dtype=np.float64)
        if not np.all(np.isfinite(x_mat)):
            raise ValueError("x entries must be finite numeric values")
    else:
        if not isinstance(x, Sequence) or len(x) < 10:
            raise ValueError("x must have at least 10 rows")
        n = len(x)
        first_row = x[0]
        if not isinstance(first_row, Sequence) or len(first_row) < 1:
            raise ValueError("x must have at least 1 feature column")
        p = len(first_row)
        if p > 30:
            raise ValueError("x must have at most 30 feature columns")
        if n < max(10, p + 2):
            raise ValueError("x must have at least max(10, n_features + 2) rows")
        x_rows: list[list[float]] = []
        for r in x:
            if not isinstance(r, Sequence) or len(r) != p:
                raise ValueError("all rows of x must have the same number of features")
            vals: list[float] = []
            for v in r:
                if (
                    isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or not math.isfinite(float(v))
                ):
                    raise ValueError("x entries must be finite numeric values")
                vals.append(float(v))
            x_rows.append(vals)
        x_mat = np.asarray(x_rows, dtype=float)

    if isinstance(y, np.ndarray):
        if y.ndim != 1 or len(y) != n:
            raise ValueError("y must have the same length as x")
        if y.dtype == np.bool_ or not np.issubdtype(y.dtype, np.number):
            raise ValueError("y must contain only integer 0 or 1 values")
        y_arr = np.asarray(y, dtype=np.float64)
        if not np.all(np.isfinite(y_arr)) or not np.all(
            (y_arr == 0.0) | (y_arr == 1.0)
        ):
            raise ValueError("y must contain only integer 0 or 1 values")
    else:
        if not isinstance(y, Sequence) or len(y) != n:
            raise ValueError("y must have the same length as x")
        y_vals: list[int] = []
        for v in y:
            if isinstance(v, bool) or not isinstance(v, int) or v not in (0, 1):
                raise ValueError("y must contain only integer 0 or 1 values")
            y_vals.append(v)
        y_arr = np.asarray(y_vals, dtype=float)

    if int(np.sum(y_arr == 1.0)) == 0 or int(np.sum(y_arr == 0.0)) == 0:
        raise ValueError("y must contain both 0 and 1 classes")

    if feature_names is not None:
        if len(feature_names) != p:
            raise ValueError(
                "feature_names length must match number of feature columns"
            )
        names = [str(nm) for nm in feature_names]
    else:
        names = [f"x{j + 1}" for j in range(p)]
    if fit_intercept:
        design = sm.add_constant(x_mat, has_constant="add")
        coef_names = ["intercept", *names]
    else:
        design = x_mat
        coef_names = list(names)

    try:
        model = sm.Logit(y_arr, design)
        res = model.fit(disp=False, maxiter=100)
    except (PerfectSeparationError, np.linalg.LinAlgError, ValueError) as exc:
        raise ValueError(f"logistic regression failed to fit: {exc}") from exc

    params = np.asarray(res.params, dtype=float)
    bse = np.asarray(res.bse, dtype=float)
    zvals = np.asarray(res.tvalues, dtype=float)
    pvals = np.asarray(res.pvalues, dtype=float)
    ci = np.asarray(res.conf_int(alpha=level), dtype=float)
    if not (
        np.all(np.isfinite(params))
        and np.all(np.isfinite(bse))
        and np.all(np.isfinite(pvals))
    ):
        raise ValueError(
            "logistic regression produced non-finite parameter estimates (check separation/collinearity)"
        )

    probs = np.asarray(res.predict(design), dtype=float)
    auc, _se = _delong_auc_and_se(probs[y_arr == 1.0], probs[y_arr == 0.0])

    coefs: list[dict[str, Any]] = []
    for idx, name in enumerate(coef_names):
        est = float(params[idx])
        lo = float(ci[idx, 0])
        hi = float(ci[idx, 1])
        or_est = float(math.exp(max(-700.0, min(700.0, est))))
        or_lo = float(math.exp(max(-700.0, min(700.0, lo))))
        or_hi = float(math.exp(max(-700.0, min(700.0, hi))))
        coefs.append(
            {
                "name": name,
                "estimate": est,
                "std_error": float(bse[idx]),
                "z_statistic": float(zvals[idx]),
                "p_value": float(pvals[idx]),
                "odds_ratio": or_est,
                "ci_low": lo,
                "ci_high": hi,
                "or_ci_low": or_lo,
                "or_ci_high": or_hi,
            }
        )

    converged = bool(res.mle_retvals.get("converged", True))
    llf = float(res.llf)
    llnull = float(res.llnull)
    pr2 = float(res.prsquared) if math.isfinite(float(res.prsquared)) else 0.0
    llr = float(res.llr) if math.isfinite(float(res.llr)) else 0.0
    llr_p = float(res.llr_pvalue) if math.isfinite(float(res.llr_pvalue)) else 1.0

    return LogisticRegressionResult(
        n=n,
        n_features=p,
        fit_intercept=bool(fit_intercept),
        converged=converged,
        log_likelihood=llf,
        null_log_likelihood=llnull,
        mcfadden_r_squared=pr2,
        aic=float(res.aic),
        bic=float(res.bic),
        llr_statistic=llr,
        llr_p_value=llr_p,
        roc_auc=float(auc),
        coefficients=coefs,
        alpha=level,
    )


__all__ = ["LogisticRegressionResult", "logistic_regression"]
