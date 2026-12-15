"""Departments, their permission tiers, and the crews that run them."""
from .crew import run_department
from .registry import Department, all_departments, classify, effective_tier

__all__ = ["Department", "all_departments", "classify", "effective_tier", "run_department"]
