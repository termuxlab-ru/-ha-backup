"""Run explicitly against the pinned Home Assistant SFTP client in CI."""
import asyncio
import getpass
from types import SimpleNamespace
import unittest

from homeassistant.components.backup.util import read_backup
from homeassistant.components.sftp_storage.client import BackupAgentClient
import test_transport


class HomeAssistantTest(unittest.TestCase):
    def test_client(self):
        fixture = test_transport.TransportTests("test_loopback")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        asyncio.run(self.transfer(fixture))

    async def transfer(self, fixture):
        connection = SimpleNamespace(
            host="127.0.0.1", port=fixture.port, username=getpass.getuser(),
            private_key_file=str(fixture.base / "key"), password=None,
            backup_location="/backup")
        entry = SimpleNamespace(runtime_data=connection)
        hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        backup = await asyncio.to_thread(read_backup, fixture.base / "data")
        self.assertEqual(backup.backup_id, "abc")

        async def chunks():
            for offset in range(0, len(fixture.raw), 4194304):
                yield fixture.raw[offset:offset+4194304]

        async with BackupAgentClient(entry, hass) as client:
            await client.async_upload_backup(chunks(), backup, lambda **kwargs: None)
        async with BackupAgentClient(entry, hass) as client:
            self.assertEqual(await client.async_list_backups(), [backup])
            stream = await client.iter_file("abc")
        downloaded = b"".join([part async for part in stream])
        self.assertEqual(downloaded, fixture.raw)
        restored = fixture.base / "restored.tar"
        await asyncio.to_thread(restored.write_bytes, downloaded)
        self.assertEqual(await asyncio.to_thread(read_backup, restored), backup)
        async with BackupAgentClient(entry, hass) as client:
            await client.async_delete_backup("abc")
            self.assertEqual(await client.async_list_backups(), [])


class RecoveryTest(unittest.TestCase):
    """Use disposable Core config directories only. Never touch the runner's HA."""
    def test_core_restore(self):
        fixture = test_transport.TransportTests("test_loopback")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        asyncio.run(self.restore(fixture))

    async def restore(self, fixture):
        import json
        import secrets
        import sqlite3
        from homeassistant.backup_restore import restore_backup, RESTORE_BACKUP_FILE, RESTORE_BACKUP_RESULT_FILE
        from homeassistant.components.backup.const import DATA_MANAGER
        from homeassistant.components.backup.manager import BackupManager, CoreBackupReaderWriter
        from homeassistant.core import HomeAssistant

        source = fixture.base / "source"
        target = fixture.base / "restored-config"
        source.mkdir()
        target.mkdir()
        (source / "configuration.yaml").write_text(
            "homeassistant:\n  name: HA Backup Lab\n  time_zone: UTC\n"
            "automation: !include automations.yaml\n")
        (source / "automations.yaml").write_text("[]\n")
        (source / ".storage").mkdir()
        token = secrets.token_hex(16)
        (source / ".storage/lab").write_text(json.dumps({"marker": token}))
        db = sqlite3.connect(source / "home-assistant_v2.db")
        with db:
            db.execute("CREATE TABLE probe (value TEXT)")
            db.execute("INSERT INTO probe VALUES (?)", (token,))
        db.close()
        (target / "configuration.yaml").write_text("old: true\n")
        (target / "obsolete").touch()
        hass = HomeAssistant(str(source))
        writer = CoreBackupReaderWriter(hass)
        hass.data[DATA_MANAGER] = BackupManager(hass, writer)
        password = secrets.token_hex(16)
        _, task = await writer.async_create_backup(
            agent_ids=["sftp_storage.lab"], backup_name="HA Recovery", extra_metadata={},
            include_addons=None, include_all_addons=False, include_database=True,
            include_folders=None, include_homeassistant=True, on_progress=lambda _: None,
            password=password)
        written = await task
        backup = written.backup
        self.assertTrue(backup.protected and backup.database_included)
        entry = SimpleNamespace(runtime_data=SimpleNamespace(
            host="127.0.0.1", port=fixture.port, username=getpass.getuser(),
            private_key_file=str(fixture.base / "key"), password=None,
            backup_location="/backup"))
        try:
            async with BackupAgentClient(entry, hass) as client:
                await client.async_upload_backup(await written.open_stream(), backup,
                                                 lambda **kwargs: None)
        finally:
            await written.release_stream()
        async with BackupAgentClient(entry, hass) as client:
            self.assertEqual(await client.async_list_backups(), [backup])
            stream = await client.iter_file(backup.backup_id)
        archive = fixture.base / "downloaded.tar"
        archive.write_bytes(b"".join([part async for part in stream]))
        self.assertEqual(archive.stat().st_size, backup.size)
        instructions = {"path": str(archive), "password": password,
                        "restore_homeassistant": True, "restore_database": True,
                        "remove_after_restore": False}
        (target / RESTORE_BACKUP_FILE).write_text(json.dumps(instructions))
        self.assertTrue(await asyncio.to_thread(restore_backup, str(target)))
        self.assertTrue(json.loads((target / RESTORE_BACKUP_RESULT_FILE).read_text())["success"])
        self.assertFalse((target / "obsolete").exists())
        self.assertFalse((target / RESTORE_BACKUP_FILE).exists())
        for path in ("configuration.yaml", "automations.yaml", ".storage/lab"):
            self.assertEqual((source / path).read_bytes(), (target / path).read_bytes())
        db = sqlite3.connect(f"file:{target}/home-assistant_v2.db?mode=ro", uri=True)
        try:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("SELECT value FROM probe").fetchone(), (token,))
        finally:
            db.close()
        async with BackupAgentClient(entry, hass) as client:
            await client.async_delete_backup(backup.backup_id)
            self.assertEqual(await client.async_list_backups(), [])
