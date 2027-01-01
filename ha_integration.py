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
