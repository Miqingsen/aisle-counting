"""Service layer wrappers for aisle counting jobs."""

__all__ = [
    "HistoryCountingJob",
    "HistoryCountingService",
    "HistoryCountingSummary",
    "RealtimeCountingJob",
    "RealtimeCountingService",
    "RealtimeCountingSummary",
]


def __getattr__(name):
    if name in {"HistoryCountingJob", "HistoryCountingService", "HistoryCountingSummary"}:
        from . import history_counting_service as module
        return getattr(module, name)
    if name in {"RealtimeCountingJob", "RealtimeCountingService", "RealtimeCountingSummary"}:
        from . import realtime_counting_service as module
        return getattr(module, name)
    raise AttributeError(name)
