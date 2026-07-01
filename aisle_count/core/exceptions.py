class AisleCountError(Exception):
    """Base exception for aisle count."""


class DetectionError(AisleCountError):
    """Detector or inference failure."""


class PipelineError(AisleCountError):
    """Video pipeline failure."""

