"""Compatibility path for restart profiles that list the compact routing helpers."""
from atlas_tectonics._private.integration.geometry.partition_routing_patch import (
    retain_compact_trace,
)

__all__ = ['retain_compact_trace']
