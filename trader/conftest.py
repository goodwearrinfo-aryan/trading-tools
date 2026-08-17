"""Pytest config — makes `src` importable without install."""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
