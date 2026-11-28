"""Compatibility helpers for Pyromod listener registries across Pyrogram forks."""
from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any


def ensure_listener_registry(client: Any, *listener_enums: type) -> MutableMapping:
    """Ensure Pyromod and Pyrogram enum keys reference the same listener lists.

    Pyromod 3.x defines its own ListenerTypes enum. Some Pyrogram forks also
    expose ListenerTypes from pyrogram.enums and initialize client.listeners
    with those keys. Enum members from distinct classes are not equal, so the
    patched MessageHandler can otherwise raise KeyError during dispatch.
    """
    registry = getattr(client, "listeners", None)
    if registry is None:
        registry = {}
    if not isinstance(registry, MutableMapping):
        raise TypeError("client.listeners must be a mutable mapping")

    for name in ("MESSAGE", "CALLBACK_QUERY"):
        keys = []
        for enum_type in listener_enums:
            key = getattr(enum_type, name, None)
            if key is not None and key not in keys:
                keys.append(key)
        if not keys:
            continue

        shared_list = next((registry[key] for key in keys if key in registry), None)
        if shared_list is None:
            shared_list = []
        for key in keys:
            registry[key] = shared_list

    client.listeners = registry
    return registry
