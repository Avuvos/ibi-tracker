"""Optional IBI SPARK auto-sync package."""

from app.spark_sync.client import SparkError
from app.spark_sync.sync import sync_spark_to_workspace

__all__ = ["SparkError", "sync_spark_to_workspace"]
