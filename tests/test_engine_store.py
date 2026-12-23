import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.engine.store import ApiError, Store

V1 = {"host": "kimhongsu@5700g-kubuntu", "port": 18339, "remote_port": 18339, "ssh_port": 0}


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name) / "tmux-image-paste"
        self.base.mkdir()
        self.config = self.base / "config.json"

    def rejects(self, code, function, *args, **kwargs):
        with self.assertRaises(ApiError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertGreaterEqual(caught.exception.status, 400)
        self.assertTrue(caught.exception.message)

    def test_v1_configuration_is_migrated(self):
        self.config.write_text(json.dumps({**V1, "port": 28339}))
        store = Store(self.base)
        (server,) = store.servers
        self.assertEqual((server.user, server.host), ("kimhongsu", "5700g-kubuntu"))
        self.assertEqual((server.ssh_port, server.remote_port), (0, 18339))
        self.assertTrue(server.enabled)
        self.assertIsNotNone(server.last_connected)
        self.assertEqual(store.settings["local_port"], 28339)
        self.assertEqual(json.loads((self.base / "config.v1.json").read_text())["port"], 28339)
        self.assertEqual(Store(self.base).servers, store.servers)

    def test_v1_alias_without_user(self):
        self.config.write_text(json.dumps({"host": "work-vps"}))
        (server,) = Store(self.base).servers
        self.assertEqual((server.user, server.host), ("", "work-vps"))

    def test_eleventh_server_is_rejected(self):
        store = Store(self.base)
        for index in range(10):
            store.add("me", f"host{index}", 0)
        self.rejects("limit_reached", store.add, "me", "host10", 0)
        self.assertEqual(len(store.servers), 10)

    def test_duplicates_are_rejected(self):
        store = Store(self.base)
        store.add("me", "host", 0)
        other = store.add("you", "host", 0)
        self.rejects("duplicate", store.add, "me", "HOST", 0)
        self.rejects("duplicate", store.update, other.id, user="me")

    def test_option_like_and_shell_values_are_rejected(self):
        store = Store(self.base)
        for host in ["-oProxyCommand=x", "a;b", "a b", "$(id)", "a\nb", "a@b", "", "::1", None, 3]:
            with self.subTest(host=host):
                self.rejects("invalid_host", store.add, "me", host, 0)
        for user in ["-l", "a;b", "a b", "a@b", None]:
            with self.subTest(user=user):
                self.rejects("invalid_user", store.add, user, "host", 0)
        for port in [-1, 65536, "22", True, 1.5, None]:
            with self.subTest(port=port):
                self.rejects("invalid_port", store.add, "me", "host", port)
        self.assertEqual(store.servers, [])

    def test_same_host_gets_distinct_tunnel_ports(self):
        store = Store(self.base)
        self.assertEqual(store.add("a", "host", 0).remote_port, 18339)
        second = store.add("b", "Host", 0)
        self.assertEqual(second.remote_port, 18340)
        self.assertEqual(store.add("c", "elsewhere", 0).remote_port, 18339)
        moved = store.add("d", "other", 0)
        self.assertEqual(store.update(moved.id, host="host").remote_port, 18341)
        self.rejects("invalid_port", store.update, second.id, remote_port=18339)
        self.rejects("invalid_port", store.update, second.id, remote_port=80)

    def test_changing_the_address_forgets_the_account(self):
        store = Store(self.base)
        server = store.add("a", "host", 0)
        store.update(server.id, last_connected="2026-12-23T00:00:00Z", account="m:1")
        self.assertEqual(store.update(server.id, remote_port=20000).account, "m:1")
        changed = store.update(server.id, host="new")
        self.assertEqual((changed.account, changed.last_connected), ("", None))

    def test_damaged_files_are_kept_and_startup_continues(self):
        for content in [b"", b"{", b"[]", b"\xff\xfe\x00", b'{"servers": 3}', b"null"]:
            with self.subTest(content=content):
                for old in self.base.glob("config*"):
                    old.unlink()
                self.config.write_bytes(content)
                store = Store(self.base)
                self.assertEqual(store.servers, [])
                (kept,) = self.base.glob("config.broken-*.json")
                self.assertEqual(kept.read_bytes(), content)
                self.assertTrue(store.notices)
                store.add("a", "host", 0)
                self.assertEqual(len(Store(self.base).servers), 1)

    def test_one_bad_server_entry_does_not_lose_the_others(self):
        store = Store(self.base)
        store.add("a", "host", 0)
        store.add("b", "host", 0)
        data = json.loads(self.config.read_text())
        data["servers"][0]["host"] = "-oProxyCommand=x"
        data["settings"]["theme"] = 5
        self.config.write_text(json.dumps(data))
        store = Store(self.base)
        self.assertEqual([server.user for server in store.servers], ["b"])
        self.assertEqual(store.settings["theme"], "system")
        self.assertEqual(len(list(self.base.glob("config.broken-*.json"))), 1)

    def test_client_id_survives_a_damaged_configuration(self):
        first = Store(self.base).client_id
        self.assertRegex(first, r"\A[0-9a-f]{32}\Z")
        self.config.write_bytes(b"")
        self.assertEqual(Store(self.base).client_id, first)

    def test_failed_save_keeps_the_previous_file(self):
        store = Store(self.base)
        store.add("a", "host", 0)
        before = self.config.read_bytes()
        with patch("desktop.engine.files.os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                store.add("b", "host", 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), ["client-id", "config.json"])
        self.assertEqual(len(store.servers), 1)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_configuration_is_private(self):
        Store(self.base).save()
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_settings_are_validated(self):
        store = Store(self.base)
        self.assertEqual(
            store.settings,
            {
                "autostart": True,
                "autoconnect": True,
                "theme": "system",
                "update_check": True,
                "local_port": 18339,
            },
        )
        store.update_settings({"theme": "dark", "local_port": 20000})
        self.assertEqual(Store(self.base).settings["theme"], "dark")
        self.rejects("invalid_port", store.update_settings, {"local_port": 80})
        for bad in [{"theme": "pink"}, {"autostart": 1}, {"nope": 1}, []]:
            self.rejects("invalid_request", store.update_settings, bad)

    def test_remove_and_unknown_ids(self):
        store = Store(self.base)
        server = store.add("a", "host", 0)
        self.assertEqual(store.remove(server.id).id, server.id)
        self.rejects("not_found", store.remove, server.id)
        self.rejects("not_found", store.update, server.id, enabled=True)


if __name__ == "__main__":
    unittest.main()
