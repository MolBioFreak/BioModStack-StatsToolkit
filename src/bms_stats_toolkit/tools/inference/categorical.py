"""Exact binomial, hypergeometric enrichment, and two-proportion tests."""

from __future__ import annotations

from dataclasses import dataclass
import math

import scipy
from scipy import stats

from bms_stats_toolkit.tools._validation import finite_scalar, significance_level


def _validate_nonneg_int(value: int, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be at least 0")
    return value


def _validate_pos_int(value: int, *, name: str) -> int:
    val = _validate_nonneg_int(value, name=name)
    if val < 1:
        raise ValueError(f"{name} must be at least 1")
    return val


def _wilson_interval(successes: int, trials: int, z: float) -> tuple[float, float]:
    p = successes / trials
    denom = 1.0 + (z * z) / trials
    center = (p + (z * z) / (2.0 * trials)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * trials)) / trials)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def wilson_score_interval(
    successes: int,
    trials: int,
    *,
    alpha: float = 0.05,
) -> tuple[float, float]:
    """Compute two-sided Wilson score confidence limits for an independent binomial proportion."""
    k = _validate_nonneg_int(successes, name="successes")
    n = _validate_pos_int(trials, name="trials")
    if k > n:
        raise ValueError("successes must not exceed trials")
    level = significance_level(alpha)
    z_crit = float(stats.norm.ppf(1.0 - level / 2.0))
    low, high = _wilson_interval(k, n, z_crit)
    return float(low), float(high)


def newcombe_wilson_difference_interval(
    successes_left: int,
    trials_left: int,
    successes_right: int,
    trials_right: int,
    *,
    alpha: float = 0.05,
) -> tuple[float, float, float]:
    """Compute (right - left, ci_low, ci_high) via Newcombe-Wilson Method 10 without hypothesis testing."""
    sl = _validate_nonneg_int(successes_left, name="successes_left")
    nl = _validate_pos_int(trials_left, name="trials_left")
    sr = _validate_nonneg_int(successes_right, name="successes_right")
    nr = _validate_pos_int(trials_right, name="trials_right")
    if sl > nl:
        raise ValueError("successes_left must not exceed trials_left")
    if sr > nr:
        raise ValueError("successes_right must not exceed trials_right")
    level = significance_level(alpha)

    p_left = sl / nl
    p_right = sr / nr
    diff = p_right - p_left
    z_crit = float(stats.norm.ppf(1.0 - level / 2.0))
    ll, ul = _wilson_interval(sl, nl, z_crit)
    lr, ur = _wilson_interval(sr, nr, z_crit)
    ci_low = max(-1.0, diff - math.sqrt((p_right - lr) ** 2 + (ul - p_left) ** 2))
    ci_high = min(1.0, diff + math.sqrt((ur - p_right) ** 2 + (p_left - ll) ** 2))
    return float(diff), float(ci_low), float(ci_high)


@dataclass(frozen=True, slots=True)
class BinomialExactResult:
    successes: int
    trials: int
    observed_proportion: float
    null_probability: float
    alternative: str
    p_value: float
    ci_low: float
    ci_high: float
    alpha: float
    significant: bool
    fold_enrichment: float
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class HypergeometricEnrichmentResult:
    population_size: int
    population_successes: int
    sample_size: int
    observed_successes: int
    expected_successes: float
    fold_enrichment: float | None
    odds_ratio: float | None
    alternative: str
    p_value: float
    alpha: float
    significant: bool
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class TwoProportionTestResult:
    successes_a: int
    trials_a: int
    successes_b: int
    trials_b: int
    method: str
    alternative: str
    proportion_a: float
    proportion_b: float
    proportion_difference: float
    z_statistic: float | None
    odds_ratio: float | None
    p_value: float
    ci_low: float
    ci_high: float
    alpha: float
    significant: bool
    backend_package: str = "scipy"
    backend_version: str = scipy.__version__
    method_version: str = "1.0.0"


def binomial_exact(
    successes: int,
    trials: int,
    null_probability: float,
    *,
    alternative: str = "two-sided",
    alpha: float = 0.05,
) -> BinomialExactResult:
    k = _validate_nonneg_int(successes, name="successes")
    n = _validate_pos_int(trials, name="trials")
    if k > n:
        raise ValueError("successes must not exceed trials")
    p0 = finite_scalar(null_probability, name="null_probability")
    if not 0.0 < p0 < 1.0:
        raise ValueError("null_probability must be greater than 0 and less than 1")
    if alternative not in {"two-sided", "greater", "less"}:
        raise ValueError("alternative must be 'two-sided', 'greater', or 'less'")
    level = significance_level(alpha)

    res = stats.binomtest(k, n, p=p0, alternative=alternative)
    ci = res.proportion_ci(confidence_level=1.0 - level, method="exact")
    obs = k / n
    p_val = float(res.pvalue)
    return BinomialExactResult(
        successes=k,
        trials=n,
        observed_proportion=float(obs),
        null_probability=float(p0),
        alternative=alternative,
        p_value=p_val,
        ci_low=float(ci.low),
        ci_high=float(ci.high),
        alpha=level,
        significant=bool(p_val < level),
        fold_enrichment=float(obs / p0),
    )


def hypergeometric_enrichment(
    population_size: int,
    population_successes: int,
    sample_size: int,
    observed_successes: int,
    *,
    alternative: str = "greater",
    alpha: float = 0.05,
) -> HypergeometricEnrichmentResult:
    big_n = _validate_pos_int(population_size, name="population_size")
    big_k = _validate_nonneg_int(population_successes, name="population_successes")
    n = _validate_pos_int(sample_size, name="sample_size")
    k = _validate_nonneg_int(observed_successes, name="observed_successes")
    if big_k > big_n:
        raise ValueError("population_successes must not exceed population_size")
    if n > big_n:
        raise ValueError("sample_size must not exceed population_size")
    if k > min(big_k, n):
        raise ValueError(
            "observed_successes must not exceed min(population_successes, sample_size)"
        )
    d = big_n - big_k - n + k
    if d < 0:
        raise ValueError("contingency table has negative cell count")
    if alternative not in {"greater", "less", "two-sided"}:
        raise ValueError("alternative must be 'greater', 'less', or 'two-sided'")
    level = significance_level(alpha)

    table = [[k, n - k], [big_k - k, d]]
    fisher = stats.fisher_exact(table, alternative=alternative)
    if alternative == "greater":
        p_val = float(stats.hypergeom.sf(k - 1, big_n, big_k, n))
    elif alternative == "less":
        p_val = float(stats.hypergeom.cdf(k, big_n, big_k, n))
    else:
        p_val = float(fisher.pvalue)

    raw_or = float(fisher.statistic)
    odds_ratio = raw_or if math.isfinite(raw_or) else None
    expected = float(n * big_k / big_n)
    fold = float(k / expected) if expected > 0.0 else None
    return HypergeometricEnrichmentResult(
        population_size=big_n,
        population_successes=big_k,
        sample_size=n,
        observed_successes=k,
        expected_successes=expected,
        fold_enrichment=fold,
        odds_ratio=odds_ratio,
        alternative=alternative,
        p_value=p_val,
        alpha=level,
        significant=bool(p_val < level),
    )


def two_proportion_test(
    successes_a: int,
    trials_a: int,
    successes_b: int,
    trials_b: int,
    *,
    method: str = "fisher_exact",
    alternative: str = "two-sided",
    alpha: float = 0.05,
) -> TwoProportionTestResult:
    sa = _validate_nonneg_int(successes_a, name="successes_a")
    na = _validate_pos_int(trials_a, name="trials_a")
    sb = _validate_nonneg_int(successes_b, name="successes_b")
    nb = _validate_pos_int(trials_b, name="trials_b")
    if sa > na:
        raise ValueError("successes_a must not exceed trials_a")
    if sb > nb:
        raise ValueError("successes_b must not exceed trials_b")
    if method not in {"z_pooled", "fisher_exact"}:
        raise ValueError("method must be 'z_pooled' or 'fisher_exact'")
    if alternative not in {"two-sided", "greater", "less"}:
        raise ValueError("alternative must be 'two-sided', 'greater', or 'less'")
    level = significance_level(alpha)

    pa = sa / na
    pb = sb / nb
    diff, ci_low, ci_high = newcombe_wilson_difference_interval(
        sb, nb, sa, na, alpha=level
    )

    if method == "fisher_exact":
        fisher = stats.fisher_exact(
            [[sa, na - sa], [sb, nb - sb]], alternative=alternative
        )
        raw_or = float(fisher.statistic)
        odds_ratio: float | None = raw_or if math.isfinite(raw_or) else None
        z_stat: float | None = None
        p_val = float(fisher.pvalue)
    else:
        p_pool = (sa + sb) / (na + nb)
        if p_pool <= 0.0 or p_pool >= 1.0:
            z_stat = 0.0
            p_val = 1.0
        else:
            se = math.sqrt(p_pool * (1.0 - p_pool) * (1.0 / na + 1.0 / nb))
            z_stat = float(diff / se)
            if alternative == "two-sided":
                p_val = float(2.0 * stats.norm.sf(abs(z_stat)))
            elif alternative == "greater":
                p_val = float(stats.norm.sf(z_stat))
            else:
                p_val = float(stats.norm.cdf(z_stat))
        odds_ratio = None

    return TwoProportionTestResult(
        successes_a=sa,
        trials_a=na,
        successes_b=sb,
        trials_b=nb,
        method=method,
        alternative=alternative,
        proportion_a=float(pa),
        proportion_b=float(pb),
        proportion_difference=float(diff),
        z_statistic=z_stat,
        odds_ratio=odds_ratio,
        p_value=p_val,
        ci_low=float(ci_low),
        ci_high=float(ci_high),
        alpha=level,
        significant=bool(p_val < level),
    )


__all__ = [
    "BinomialExactResult",
    "HypergeometricEnrichmentResult",
    "TwoProportionTestResult",
    "binomial_exact",
    "hypergeometric_enrichment",
    "newcombe_wilson_difference_interval",
    "two_proportion_test",
    "wilson_score_interval",
]
