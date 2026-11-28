import unittest
from enum import Enum

from modules.pyromod_compat import ensure_listener_registry


class PyrogramListenerTypes(Enum):
    MESSAGE = "message"
    CALLBACK_QUERY = "callback_query"


class PyromodListenerTypes(Enum):
    MESSAGE = "message"
    CALLBACK_QUERY = "callback_query"


class FakeClient:
    def __init__(self, listeners):
        self.listeners = listeners


class ListenerRegistryTests(unittest.TestCase):
    def test_aliases_pyrogram_keys_to_pyromod_keys(self):
        message_list = ["pending-message"]
        callback_list = ["pending-callback"]
        client = FakeClient({
            PyrogramListenerTypes.MESSAGE: message_list,
            PyrogramListenerTypes.CALLBACK_QUERY: callback_list,
        })

        registry = ensure_listener_registry(
            client, PyromodListenerTypes, PyrogramListenerTypes
        )

        self.assertIs(registry[PyromodListenerTypes.MESSAGE], message_list)
        self.assertIs(registry[PyrogramListenerTypes.MESSAGE], message_list)
        self.assertIs(registry[PyromodListenerTypes.CALLBACK_QUERY], callback_list)
        self.assertIs(registry[PyrogramListenerTypes.CALLBACK_QUERY], callback_list)

    def test_preserves_pyromod_keys_and_adds_fork_aliases(self):
        message_list = ["active"]
        client = FakeClient({PyromodListenerTypes.MESSAGE: message_list})

        registry = ensure_listener_registry(
            client, PyromodListenerTypes, PyrogramListenerTypes
        )

        self.assertIs(registry[PyrogramListenerTypes.MESSAGE], message_list)
        self.assertIn(PyromodListenerTypes.CALLBACK_QUERY, registry)
        self.assertIn(PyrogramListenerTypes.CALLBACK_QUERY, registry)

    def test_creates_both_listener_lists_when_registry_is_empty(self):
        client = FakeClient({})
        registry = ensure_listener_registry(
            client, PyromodListenerTypes, PyrogramListenerTypes
        )
        self.assertEqual(registry[PyromodListenerTypes.MESSAGE], [])
        self.assertEqual(registry[PyromodListenerTypes.CALLBACK_QUERY], [])
        self.assertIs(registry[PyromodListenerTypes.MESSAGE], registry[PyrogramListenerTypes.MESSAGE])
        self.assertIs(registry[PyromodListenerTypes.CALLBACK_QUERY], registry[PyrogramListenerTypes.CALLBACK_QUERY])


    def test_real_pyrofork_pyromod_message_handler_dispatch_check(self):
        # This exercises the exact Pyromod MessageHandler path that previously
        # raised KeyError when the two libraries used different Enum classes.
        import asyncio
        from types import SimpleNamespace

        from pyromod import Client
        from pyromod.types import Identifier, ListenerTypes as RealPyromodTypes
        from pyrogram.enums import ListenerTypes as RealPyrogramTypes
        from pyrogram.handlers import MessageHandler

        client = Client(
            "pyromod-compat-test",
            api_id=12345,
            api_hash="0" * 32,
            in_memory=True,
        )
        ensure_listener_registry(client, RealPyromodTypes, RealPyrogramTypes)

        message = SimpleNamespace(
            id=1,
            chat=SimpleNamespace(id=12345, username=None),
            from_user=None,
        )
        handler = MessageHandler(lambda _client, _message: None)
        matched, listener = asyncio.run(
            handler.check_if_has_matching_listener(client, message)
        )
        self.assertFalse(matched)
        self.assertIsNone(listener)

    def test_rejects_non_mutable_registry(self):
        client = FakeClient([])
        with self.assertRaises(TypeError):
            ensure_listener_registry(client, PyromodListenerTypes)


if __name__ == "__main__":
    unittest.main()
