"""
SmartCart ML Intelligence Module
=================================
Three ML models:
  1. SalesForecaster    — predicts next 7 days of sales per product (ARIMA-style linear regression)
  2. InventoryRiskPredictor — flags low-stock risk before it happens
  3. DynamicPricer      — recommends adjusted prices based on demand, stock, time-of-day
"""

import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import StandardScaler


# ---------------------------------------------------------------------------
# 1. TIME SERIES FORECASTER
# ---------------------------------------------------------------------------
class SalesForecaster:
    """
    Forecasts the next N days of sales for a given product using:
      - Day-of-week one-hot encoding (seasonality)
      - Linear trend feature (week index)
      - Lag-7 feature (same weekday last week — ARIMA AR term)
      - Exponential Weighted Moving Average smoothing (LSTM-like)
    """

    def __init__(self, n_forecast=7):
        self.n_forecast = n_forecast
        self.model = LinearRegression()
        self.scaler = StandardScaler()
        self.fitted = False

    def _build_features(self, df: pd.DataFrame):
        """Build feature matrix from a DataFrame with columns [date, quantity_sold]."""
        df = df.copy().sort_values('date').reset_index(drop=True)
        df['dow'] = df['date'].dt.dayofweek          # 0=Mon … 6=Sun
        df['week_idx'] = (df['date'] - df['date'].min()).dt.days // 7
        # Lag-7: same weekday last week
        df['lag7'] = df['quantity_sold'].shift(7).fillna(df['quantity_sold'].mean())
        # EWMA smoothed (LSTM-like memory)
        df['ewma'] = df['quantity_sold'].ewm(span=7, adjust=False).mean()
        # One-hot for day of week
        dow_dummies = pd.get_dummies(df['dow'], prefix='dow')
        for col in [f'dow_{i}' for i in range(7)]:
            if col not in dow_dummies:
                dow_dummies[col] = 0
        dow_dummies = dow_dummies[[f'dow_{i}' for i in range(7)]]
        feature_df = pd.concat([df[['week_idx', 'lag7', 'ewma']], dow_dummies], axis=1)
        return feature_df.values.astype(float), df

    def fit(self, sales_records: list):
        """
        sales_records: list of dicts with keys 'date' (date obj) and 'quantity_sold' (int)
        """
        if len(sales_records) < 14:
            self.fitted = False
            return self

        df = pd.DataFrame(sales_records)
        df['date'] = pd.to_datetime(df['date'])
        X, df = self._build_features(df)
        y = df['quantity_sold'].values

        X_scaled = self.scaler.fit_transform(X)
        self.model.fit(X_scaled, y)
        self._last_df = df
        self._last_X = X
        self.fitted = True
        return self

    def predict(self):
        """Returns list of dicts: [{date, predicted, lower, upper}] for next N days."""
        if not self.fitted:
            return []

        df = self._last_df.copy()
        last_date = df['date'].max()
        last_ewma = df['ewma'].iloc[-1]
        last_week_idx = df['week_idx'].iloc[-1]

        results = []
        for i in range(1, self.n_forecast + 1):
            future_date = last_date + timedelta(days=i)
            dow = future_date.dayofweek
            week_idx = last_week_idx + (i // 7) + 1

            # Lag-7: look back 7 days in our known data
            lag7_date = future_date - timedelta(days=7)
            lag7_row = df[df['date'] == lag7_date]
            lag7_val = lag7_row['quantity_sold'].values[0] if len(lag7_row) > 0 else df['quantity_sold'].mean()

            # Update EWMA
            last_ewma = 0.25 * lag7_val + 0.75 * last_ewma

            row = np.zeros(10)
            row[0] = week_idx
            row[1] = lag7_val
            row[2] = last_ewma
            row[3 + dow] = 1  # dow one-hot

            row_scaled = self.scaler.transform(row.reshape(1, -1))
            pred = float(self.model.predict(row_scaled)[0])
            pred = max(0, round(pred, 1))

            # Confidence band (±15% based on model residuals)
            std_estimate = max(1.0, pred * 0.15)
            results.append({
                'date': future_date.strftime('%Y-%m-%d'),
                'predicted': pred,
                'lower': max(0, round(pred - std_estimate, 1)),
                'upper': round(pred + std_estimate, 1),
            })

        return results

    def get_historical_summary(self, sales_records: list, days=14):
        """Returns last N days of actual sales for chart overlay."""
        if not sales_records:
            return []
        df = pd.DataFrame(sales_records)
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date').tail(days)
        return [
            {'date': row['date'].strftime('%Y-%m-%d'), 'actual': int(row['quantity_sold'])}
            for _, row in df.iterrows()
        ]


# ---------------------------------------------------------------------------
# 2. INVENTORY RISK PREDICTOR
# ---------------------------------------------------------------------------
class InventoryRiskPredictor:
    """
    Computes inventory risk per product based on:
      - 7-day average daily demand (from sales history)
      - Current stock level
    Outputs: days_remaining, risk_level, reorder_quantity
    """

    RISK_THRESHOLDS = {
        'Critical': 3,   # ≤3 days stock
        'High':     7,   # ≤7 days
        'Medium':   14,  # ≤14 days
        'Low':      float('inf'),
    }

    RISK_COLORS = {
        'Critical': '#ff4d6d',
        'High':     '#ff9f43',
        'Medium':   '#ffd166',
        'Low':      '#00e5a0',
    }

    def predict(self, product_id: int, product_name: str, sales_records: list,
                current_stock: int, reorder_point: int = 50) -> dict:
        if not sales_records:
            avg_daily_demand = 1.0
        else:
            df = pd.DataFrame(sales_records)
            df['date'] = pd.to_datetime(df['date'])
            # Weight recent days more heavily (last 7 days 2×)
            recent = df.tail(7)['quantity_sold'].mean() if len(df) >= 7 else df['quantity_sold'].mean()
            overall = df['quantity_sold'].mean()
            avg_daily_demand = round(0.6 * recent + 0.4 * overall, 2)

        avg_daily_demand = max(avg_daily_demand, 0.1)
        days_remaining = round(current_stock / avg_daily_demand, 1)

        risk_level = 'Low'
        for level, threshold in self.RISK_THRESHOLDS.items():
            if days_remaining <= threshold:
                risk_level = level
                break

        # Reorder quantity = 30-day supply - current stock (min 0)
        reorder_qty = max(0, int(avg_daily_demand * 30) - current_stock)

        # Stock health % (capped at 100%)
        stock_health = min(100, round((current_stock / max(reorder_point, 1)) * 100))

        return {
            'product_id': product_id,
            'product_name': product_name,
            'current_stock': current_stock,
            'avg_daily_demand': avg_daily_demand,
            'days_remaining': days_remaining,
            'risk_level': risk_level,
            'risk_color': self.RISK_COLORS[risk_level],
            'reorder_qty': reorder_qty,
            'stock_health': stock_health,
        }


# ---------------------------------------------------------------------------
# 3. DYNAMIC PRICER
# ---------------------------------------------------------------------------
class DynamicPricer:
    """
    Recommends adjusted prices using three multipliers:
      - Demand multiplier: recent sales vs. 4-week baseline
      - Stock multiplier: low stock → slight premium; excess → slight discount
      - Time-of-day multiplier: peak hours → slight premium
    Price adjustment capped at ±25% of base price.
    """

    def __init__(self, max_adjustment=0.25):
        self.max_adjustment = max_adjustment

    def _demand_multiplier(self, sales_records: list) -> tuple[float, str]:
        if not sales_records or len(sales_records) < 7:
            return 1.0, 'Stable demand'
        df = pd.DataFrame(sales_records)
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date')

        recent_7 = df.tail(7)['quantity_sold'].mean()
        baseline_28 = df.tail(28)['quantity_sold'].mean() if len(df) >= 28 else df['quantity_sold'].mean()

        if baseline_28 == 0:
            return 1.0, 'Stable demand'

        ratio = recent_7 / baseline_28
        if ratio > 1.3:
            return 1.12, 'High demand surge 🔥'
        elif ratio > 1.1:
            return 1.06, 'Demand trending up ↑'
        elif ratio < 0.7:
            return 0.90, 'Low demand — clearance ↓'
        elif ratio < 0.9:
            return 0.96, 'Demand softening ↓'
        else:
            return 1.0, 'Stable demand'

    def _stock_multiplier(self, current_stock: int, avg_daily_demand: float) -> tuple[float, str]:
        if avg_daily_demand <= 0:
            return 1.0, 'Normal stock'
        days_remaining = current_stock / avg_daily_demand
        if days_remaining <= 3:
            return 1.15, 'Critical stock — scarcity premium ⚠️'
        elif days_remaining <= 7:
            return 1.08, 'Low stock — slight premium'
        elif days_remaining > 60:
            return 0.92, 'Overstocked — discount to clear'
        elif days_remaining > 30:
            return 0.97, 'High stock — mild discount'
        else:
            return 1.0, 'Normal stock'

    def _time_of_day_multiplier(self, hour: int = None) -> tuple[float, str]:
        if hour is None:
            hour = datetime.now().hour
        if 7 <= hour <= 9:
            return 1.05, 'Morning rush hour 🌅'
        elif 12 <= hour <= 14:
            return 1.04, 'Lunch hour peak 🍽️'
        elif 18 <= hour <= 21:
            return 1.06, 'Evening peak 🌆'
        elif 0 <= hour <= 6:
            return 0.95, 'Off-peak hours 🌙'
        else:
            return 1.0, 'Normal hours'

    def recommend(self, product_id: int, product_name: str, base_price: float,
                  sales_records: list, current_stock: int,
                  avg_daily_demand: float = None) -> dict:
        if avg_daily_demand is None:
            if sales_records:
                df = pd.DataFrame(sales_records)
                avg_daily_demand = df['quantity_sold'].mean()
            else:
                avg_daily_demand = 1.0

        dm, demand_reason = self._demand_multiplier(sales_records)
        sm, stock_reason = self._stock_multiplier(current_stock, avg_daily_demand)
        tm, time_reason = self._time_of_day_multiplier()

        # Combined multiplier, clamped
        combined = dm * sm * tm
        combined = max(1 - self.max_adjustment, min(1 + self.max_adjustment, combined))

        recommended_price = round(base_price * combined, 2)
        adjustment_pct = round((combined - 1) * 100, 1)

        reasons = []
        if dm != 1.0:
            reasons.append(demand_reason)
        if sm != 1.0:
            reasons.append(stock_reason)
        if tm != 1.0:
            reasons.append(time_reason)
        if not reasons:
            reasons.append('No adjustment needed')

        return {
            'product_id': product_id,
            'product_name': product_name,
            'base_price': base_price,
            'recommended_price': recommended_price,
            'adjustment_pct': adjustment_pct,
            'reasons': reasons,
            'demand_multiplier': round(dm, 3),
            'stock_multiplier': round(sm, 3),
            'time_multiplier': round(tm, 3),
        }


# ---------------------------------------------------------------------------
# Synthetic Data Generator (for demo when real data is sparse)
# ---------------------------------------------------------------------------
def generate_synthetic_sales(product_id: int, base_price: float,
                              days: int = 90, seed: int = None) -> list:
    """
    Generates realistic synthetic daily sales records for a product.
    Incorporates:
      - Day-of-week seasonality (weekends spike for snacks/beverages, weekdays for staples)
      - Upward or downward trend
      - Random noise
      - Occasional spikes (promotions)
    """
    if seed is None:
        seed = product_id * 42
    rng = np.random.default_rng(seed)

    # Base demand inversely correlated with price (cheaper = higher volume)
    base_demand = max(2, int(200 / (base_price ** 0.5)))

    # Trend: slight increase over time (0.5–2% per week)
    trend_rate = rng.uniform(0.005, 0.02) * rng.choice([-1, 1])

    # DOW pattern: index 0=Mon … 6=Sun
    dow_pattern = rng.uniform(0.8, 1.3, size=7)
    # Smooth it slightly
    dow_pattern = (dow_pattern + np.roll(dow_pattern, 1)) / 2

    today = datetime.now().date()
    start_date = today - timedelta(days=days)

    records = []
    for d in range(days):
        date = start_date + timedelta(days=d)
        dow = date.weekday()
        trend_mult = 1 + trend_rate * (d / 7)
        dow_mult = dow_pattern[dow]

        # Occasional promotion spike (5% probability)
        promo_mult = rng.choice([1.0, 1.5, 2.0], p=[0.93, 0.05, 0.02])

        # Noise
        noise = rng.normal(1.0, 0.12)

        qty = int(max(0, base_demand * trend_mult * dow_mult * promo_mult * noise))
        records.append({'date': date, 'quantity_sold': qty})

    return records
