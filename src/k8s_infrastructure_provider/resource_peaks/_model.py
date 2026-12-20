"""Limits and persisted JSON fields shared by the peak window."""

from typing import Any

type Document = dict[str, Any]
SECOND = 1_000_000_000
GIB = 1024**3
SCHEMA = "resource-peaks.v1"

MAX_DURATION_SECONDS = 1800
MAX_INTERVAL_SECONDS = 60
MAX_SAMPLES = 61
IDENTITY_TIMEOUT = 90
RECEIPT_SETUP_TIMEOUT = 15
RECEIPT_FINAL_TIMEOUT = 5
SAMPLING_GRACE = 20
MAX_RECEIPT_BYTES = 64 * 1024**2
RECEIPT_ALLOCATION_MARGIN = 1024**2

CPU_FIELDS = {
    "usage_usec": "usageUsec",
    "nr_periods": "periods",
    "nr_throttled": "throttledPeriods",
    "throttled_usec": "throttledUsec",
}
