"""Incremental relational operators."""

from ripple.operators.base import BinaryOperator, UnaryOperator
from ripple.operators.filter import Filter
from ripple.operators.project import Project

__all__ = ["BinaryOperator", "Filter", "Project", "UnaryOperator"]
