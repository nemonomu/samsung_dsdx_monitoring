"""Opt-in switches for the DX performance rollout."""
import os


def phase2_enabled():
    return os.environ.get('DX_PHASE2_OPTIMIZATIONS') == '1'


def rule_cache_enabled():
    return os.environ.get('DX_RULE_CONFIG_CACHE') == '1'

