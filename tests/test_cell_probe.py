import asyncio
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

p = Path(__file__).resolve().parents[1] / 'custom_components/huawei_bat/cell_probe.py'
spec = importlib.util.spec_from_file_location('cell_probe', p)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class FakeClient:
    connected = True
    unit_id = 1
    def __init__(self, values):
        self.read_holding_registers = AsyncMock(return_value=values)

class FakeDevice:
    def __init__(self, values):
        self.client = FakeClient(values)
        self.update_lock = asyncio.Lock()

class TestCellProbe(unittest.IsolatedAsyncioTestCase):
    async def test_exactly_one_read_on_shared_client(self):
        d = FakeDevice([3250]*15+[3260])
        async def read(**kw):
            self.assertTrue(d.update_lock.locked())
            return [3250]*15+[3260]
        d.client.read_holding_registers.side_effect=read
        result=await m.probe_once(d,38464,[{'voltage_v':52.0}])
        d.client.read_holding_registers.assert_awaited_once_with(start_address=38464,quantity=16)
        self.assertEqual(result['status'],'unverified_cell_candidate')
        self.assertFalse(result['verified'])
        self.assertEqual(result['candidate_delta_mv'],10)
        self.assertAlmostEqual(result['candidate_sum_v'],52.01)
        self.assertEqual(len(result['nearby_pack_voltages']),1)
        self.assertFalse(d.update_lock.locked())

    async def test_no_read_when_disconnected_or_no_pack_voltage(self):
        d=FakeDevice([3300]*16)
        self.assertFalse((await m.probe_once(d,38464,[]))['network_read'])
        d.client.connected=False
        self.assertFalse((await m.probe_once(d,38464,[{'voltage_v':52}]))['network_read'])
        d.client.read_holding_registers.assert_not_awaited()

    async def test_waits_for_upstream_and_reads_once(self):
        d=FakeDevice([3300]*16)
        async with d.update_lock:
            task=asyncio.create_task(m.probe_once(d,38464,[{'voltage_v':52.8}]))
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            d.client.read_holding_registers.assert_not_awaited()
        result=await task
        self.assertEqual(result['status'],'unverified_cell_candidate')
        self.assertTrue(result['network_read'])
        self.assertGreaterEqual(result['lock_wait_seconds'],0)
        d.client.read_holding_registers.assert_awaited_once()
        self.assertFalse(d.update_lock.locked())

    async def test_timeout_does_not_release_upstream_lock(self):
        d=FakeDevice([3300]*16)
        async with d.update_lock:
            with patch.object(m,'LOCK_WAIT_SECONDS',0.01):
                result=await m.probe_once(d,38464,[{'voltage_v':52}])
            self.assertTrue(d.update_lock.locked())
        self.assertEqual(result['status'],'upstream_lock_timeout')
        self.assertFalse(result['network_read'])
        d.client.read_holding_registers.assert_not_awaited()
        async with d.update_lock:
            self.assertTrue(d.update_lock.locked())

    async def test_disconnect_during_wait(self):
        d=FakeDevice([3300]*16)
        async with d.update_lock:
            task=asyncio.create_task(m.probe_once(d,38464,[{'voltage_v':52}]))
            await asyncio.sleep(0)
            d.client.connected=False
        result=await task
        self.assertEqual(result['status'],'no_healthy_shared_connection')
        d.client.read_holding_registers.assert_not_awaited()
        self.assertFalse(d.update_lock.locked())

    async def test_pack_voltage_rechecked_after_wait(self):
        d=FakeDevice([3300]*16)
        result=await m.probe_once(d,38464,[{'voltage_v':52}],lambda:[])
        self.assertEqual(result['status'],'no_healthy_shared_connection')
        self.assertFalse(result['network_read'])
        d.client.read_holding_registers.assert_not_awaited()
        self.assertFalse(d.update_lock.locked())

    async def test_cancelled_wait_does_not_release_upstream_lock(self):
        d=FakeDevice([3300]*16)
        async with d.update_lock:
            task=asyncio.create_task(m.probe_once(d,38464,[{'voltage_v':52}]))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(d.update_lock.locked())
        d.client.read_holding_registers.assert_not_awaited()

    async def test_wait_limit_is_configurable_and_queues(self):
        d = FakeDevice([3200]*16)
        async with d.update_lock:
            task = asyncio.create_task(m.probe_once(
                d, 38464, [{'voltage_v': 51.2}], wait_seconds=0.5))
            await asyncio.sleep(0.03)
            self.assertFalse(task.done())
            d.client.read_holding_registers.assert_not_awaited()
        result = await task
        self.assertEqual(result['lock_wait_limit_seconds'], 0.5)
        self.assertTrue(result['lock_busy_at_start'])
        self.assertTrue(result['network_read'])
        d.client.read_holding_registers.assert_awaited_once()

    async def test_shared_lock_inventory(self):
        a, b, c = (FakeDevice([]) for _ in range(3))
        b.update_lock = a.update_lock
        devices = [('a', a), ('b', b), ('c', c)]
        async with a.update_lock:
            self.assertEqual(m.lock_inventory(devices, a),
                             {'update_lock_locked': True, 'shared_lock_with': ['b']})
            self.assertEqual(m.lock_inventory(devices, c),
                             {'update_lock_locked': False, 'shared_lock_with': []})

    async def test_reloaded_upstream_during_wait_is_not_used(self):
        d = FakeDevice([3300]*16)
        async with d.update_lock:
            task = asyncio.create_task(m.probe_once(
                d, 38464, [{'voltage_v': 52}], still_current=lambda: False))
            await asyncio.sleep(0)
        result = await task
        self.assertEqual(result['status'], 'upstream_device_replaced')
        self.assertFalse(result['network_read'])
        self.assertFalse(d.update_lock.locked())
        d.client.read_holding_registers.assert_not_awaited()

    async def test_invalid_wait_limit_never_reads(self):
        d = FakeDevice([3300]*16)
        for wait in (0, -1, 181, True, '120', float('nan')):
            result = await m.probe_once(d, 38464, [{'voltage_v': 52}], wait_seconds=wait)
            self.assertEqual(result['status'], 'invalid_wait_seconds')
        d.client.read_holding_registers.assert_not_awaited()

    async def test_no_read_outside_range(self):
        d=FakeDevice([3300]*16)
        for a in (0,38463,38545,65535):
            self.assertEqual((await m.probe_once(d,a,[{'voltage_v':52}]))['status'],'address_outside_experimental_range')
        d.client.read_holding_registers.assert_not_awaited()

    async def test_no_retry_on_failure(self):
        d=FakeDevice(None)
        d.client.read_holding_registers.side_effect=TimeoutError()
        result=await m.probe_once(d,38464,[{'voltage_v':52}])
        self.assertEqual(result['status'],'read_failed')
        self.assertEqual(result['error_type'],'TimeoutError')
        self.assertFalse(result['verified'])
        self.assertTrue(result['network_read'])
        d.client.read_holding_registers.assert_awaited_once()
        self.assertFalse(d.update_lock.locked())

    async def test_unsupported_client(self):
        d=FakeDevice(None)
        d.client.read_holding_registers=None
        self.assertEqual((await m.probe_once(d,38464,[{'voltage_v':52}]))['status'],'unsupported_shared_client_api')

    def test_bad_or_non_cell_values(self):
        self.assertEqual(m.assess_words([3300]*15,[])['status'],'unexpected_response')
        self.assertEqual(m.assess_words([3300]*15+[65535],[])['status'],'no_plausible_cell_pattern')
        self.assertEqual(m.assess_words([3300]*15+[True],[])['status'],'unexpected_response')

if __name__ == '__main__':
    unittest.main()
