"""Unit tests for ML feature builder."""

import unittest
import numpy as np
import pandas as pd
from ml_features import (
    rolling_stats, 
    rolling_trend, 
    regime_flags, 
    time_features, 
    expiry_features,
    cross_asset_features,
    portfolio_heat,
    normalize_symbol_for_features
)


class TestMLFeatures(unittest.TestCase):
    """Test cases for ML feature builder functions."""
    
    def setUp(self):
        """Set up test data."""
        # Create sample time series data
        dates = pd.date_range('2026-01-01', periods=100, freq='5min')
        self.test_series = pd.Series(
            np.random.randn(100).cumsum() + 100, 
            index=dates,
            name='test_series'
        )
        
        # Create sample timestamp index for time features
        self.test_timestamps = pd.date_range('2026-01-01', periods=10, freq='h')
        
        # Create sample data for expiry features
        self.test_expiry = pd.Series(
            np.linspace(0, 30, 10),  # 0 to 30 days to expiry
            index=self.test_timestamps
        )
        
        # Create sample data for cross-asset features
        self.test_btc = pd.Series(
            np.random.randn(50).cumsum() + 100,
            index=pd.date_range('2026-01-01', periods=50, freq='h')
        )
        self.test_eth = pd.Series(
            np.random.randn(50).cumsum() + 50,
            index=pd.date_range('2026-01-01', periods=50, freq='h')
        )
        
    def test_rolling_stats(self):
        """Test rolling stats function."""
        result = rolling_stats(self.test_series, [12, 24], 'test')
        
        # Check that expected columns are created
        expected_cols = [
            'test_mean_12', 'test_std_12', 'test_z_12', 'test_skew_12',
            'test_mean_24', 'test_std_24', 'test_z_24', 'test_skew_24'
        ]
        for col in expected_cols:
            self.assertIn(col, result.columns)
            
        # Check that values are shifted (no lookahead bias)
        # The first valid value should be at index 12 (for window 12) 
        # because we use shift(1)
        self.assertTrue(pd.isna(result.iloc[0]['test_mean_12']))
        self.assertFalse(pd.isna(result.iloc[12]['test_mean_12']))
        
    def test_rolling_trend(self):
        """Test rolling trend function."""
        result = rolling_trend(self.test_series, 12, 'test')
        
        self.assertIsInstance(result, pd.Series)
        self.assertEqual(result.name, 'test_trend_12')
        
        # Should have NaN for first few values due to min_periods and shift
        self.assertTrue(pd.isna(result.iloc[0]))
        self.assertFalse(pd.isna(result.iloc[12]))
        
    def test_regime_flags(self):
        """Test regime flags function."""
        result = regime_flags(self.test_series, threshold=0.5, window=20, prefix='test')
        
        # Check that expected columns are created
        expected_cols = ['test_above_0.5_20', 'test_below_0.5_20']
        for col in expected_cols:
            self.assertIn(col, result.columns)
            
        # Values should be between 0 and 1 (proportions) or NaN
        for col in expected_cols:
            # Check that non-NaN values are between 0 and 1
            non_nan_values = result[col].dropna()
            if len(non_nan_values) > 0:
                self.assertTrue((non_nan_values >= 0).all() and 
                               (non_nan_values <= 1).all(),
                               f"Column {col} has values outside [0,1]: {non_nan_values}")
        
    def test_time_features(self):
        """Test time features function."""
        result = time_features(self.test_timestamps)
        
        # Check that expected columns are created
        expected_cols = ['sin_hour', 'cos_hour', 'sin_dow', 'cos_dow', 
                        'asia_session', 'london_session', 'ny_session']
        for col in expected_cols:
            self.assertIn(col, result.columns)
            
        # Check that sin/cos values are in [-1, 1]
        self.assertTrue((result['sin_hour'] >= -1).all() and (result['sin_hour'] <= 1).all())
        self.assertTrue((result['cos_hour'] >= -1).all() and (result['cos_hour'] <= 1).all())
        
        # Check that session flags are 0 or 1
        for session in ['asia_session', 'london_session', 'ny_session']:
            self.assertTrue((result[session] == 0).any() or (result[session] == 1).any())
            self.assertTrue(((result[session] == 0) | (result[session] == 1)).all())
            
    def test_expiry_features(self):
        """Test expiry features function."""
        result = expiry_features(self.test_expiry)
        
        # Check that expected columns are created
        expected_cols = ['days_to_expiry', 'days_to_expiry_norm', 'is_roll_period', 'is_front_week']
        for col in expected_cols:
            self.assertIn(col, result.columns)
            
        # Check days_to_expiry_norm is between 0 and 1
        self.assertTrue((result['days_to_expiry_norm'] >= 0).all() and 
                       (result['days_to_expiry_norm'] <= 1).all())
        
        # Check is_roll_period (should be 1 when days <= 14)
        roll_period_expected = (self.test_expiry <= 14).astype(int)
        roll_period_expected.name = 'is_roll_period'  # Match the name
        pd.testing.assert_series_equal(result['is_roll_period'], roll_period_expected)
        
        # Check is_front_week (should be 1 when days <= 7)
        front_week_expected = (self.test_expiry <= 7).astype(int)
        front_week_expected.name = 'is_front_week'  # Match the name
        pd.testing.assert_series_equal(result['is_front_week'], front_week_expected)
        
    def test_cross_asset_features(self):
        """Test cross-asset features function."""
        result = cross_asset_features(self.test_btc, self.test_eth, 20, 'test')
        
        # Check that expected columns are created
        expected_cols = ['test_corr_20', 'test_spread', 'test_spread_z_20', 'test_ratio']
        for col in expected_cols:
            self.assertIn(col, result.columns)
            
        # Correlation should be between -1 and 1 (ignoring NaN values)
        corr_series = result['test_corr_20'].dropna()
        if len(corr_series) > 0:
            self.assertTrue((corr_series >= -1).all() and 
                           (corr_series <= 1).all())
        
    def test_portfolio_heat(self):
        """Test portfolio heat function."""
        open_positions = pd.Series([0, 5, 10, 15], index=[0, 1, 2, 3])
        result = portfolio_heat(open_positions, max_open=10)
        
        self.assertIsInstance(result, pd.Series)
        self.assertEqual(result.name, 'portfolio_heat')
        
        # Should be clipped between 0 and 1
        expected = pd.Series([0.0, 0.5, 1.0, 1.0], index=[0, 1, 2, 3], name='portfolio_heat')
        pd.testing.assert_series_equal(result, expected)
        
    def test_normalize_symbol_for_features(self):
        """Test symbol normalization function."""
        # Test cases: input -> expected output
        test_cases = [
            ("BTC/USDT:USDT", "BTC/USDT"),
            ("ETH/USDT", "ETH/USDT"),
            ("SOL", "SOL/USDT"),
            ("BTC~USDT", "BTC/USDT"),
            ("ETH", "ETH/USDT"),
            ("BTC", "BTC/USDT"),
        ]
        
        for input_sym, expected in test_cases:
            with self.subTest(input_sym=input_sym):
                result = normalize_symbol_for_features(input_sym)
                self.assertEqual(result, expected)


if __name__ == '__main__':
    unittest.main()