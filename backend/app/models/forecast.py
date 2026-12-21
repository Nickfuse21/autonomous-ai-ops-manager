from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

VERSION = "holt-damped-1.0"


@dataclass
class ForecastResult:
    predicted_sales: float
    confidence: float
    version: str = VERSION
    points: list[float] = field(default_factory=list)
    lower: list[float] = field(default_factory=list)
    upper: list[float] = field(default_factory=list)
    residual_std: float = 0.0

    @property
    def daily_mean(self) -> float:
        return float(np.mean(self.points)) if self.points else 0.0


class SalesForecaster:
    """Damped-trend exponential smoothing (Holt) with an empirical error band.

    Small, dependency-free and stable on short daily series, which is what most
    shops have per SKU. The interface is deliberately narrow so a heavier model can
    replace it without touching the agents.
    """

    def __init__(self, alpha: float = 0.45, beta: float = 0.15, phi: float = 0.9) -> None:
        self.alpha = alpha
        self.beta = beta
        self.phi = phi

    def forecast(self, series: list[float], horizon: int = 7) -> ForecastResult:
        values = [float(v) for v in series if v is not None and math.isfinite(float(v))]
        if not values:
            return ForecastResult(predicted_sales=0.0, confidence=0.2)
        if len(values) == 1:
            level = values[0]
            points = [round(level, 3)] * horizon
            spread = 0.5 * level
            return ForecastResult(
                predicted_sales=round(level, 3),
                confidence=0.3,
                points=points,
                lower=[round(max(0.0, level - spread), 3)] * horizon,
                upper=[round(level + spread, 3)] * horizon,
                residual_std=spread,
            )

        level = values[0]
        trend = values[1] - values[0]
        residuals: list[float] = []
        for value in values[1:]:
            predicted = level + self.phi * trend
            residuals.append(value - predicted)
            new_level = self.alpha * value + (1 - self.alpha) * predicted
            trend = self.beta * (new_level - level) + (1 - self.beta) * self.phi * trend
            level = new_level

        resid = np.array(residuals[1:] if len(residuals) > 2 else residuals, dtype=float)
        sigma = float(np.sqrt(np.mean(resid**2))) if resid.size else 0.0

        points, lower, upper = [], [], []
        damp = 0.0
        for h in range(1, horizon + 1):
            damp += self.phi**h
            point = max(0.0, level + damp * trend)
            width = 1.28 * sigma * math.sqrt(h)  # ~80% interval
            points.append(round(point, 3))
            lower.append(round(max(0.0, point - width), 3))
            upper.append(round(point + width, 3))

        scale = max(float(np.mean(values)), 1e-6)
        noise = min(1.0, sigma / scale)
        history_factor = min(len(values), 28) / 28
        confidence = 0.35 + 0.4 * history_factor + 0.2 * (1 - noise)
        return ForecastResult(
            predicted_sales=points[0],
            confidence=round(min(confidence, 0.95), 4),
            points=points,
            lower=lower,
            upper=upper,
            residual_std=round(sigma, 4),
        )

    def predict_next_sales(
        self, recent_sales: list[float], traffic: float = 0.0, conversions: float = 0.0, horizon: int = 7
    ) -> ForecastResult:
        """Kept for 0.x callers. Traffic and conversions are no longer used."""
        return self.forecast(recent_sales, horizon=horizon)
