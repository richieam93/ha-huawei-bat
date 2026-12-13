import importlib.util
from pathlib import Path
import unittest

p = Path(__file__).resolve().parents[1] / "custom_components/huawei_bat/model.py"
spec = importlib.util.spec_from_file_location("model", p)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class TestModel(unittest.TestCase):
    def test_discovery(self):
        result = m.discover([("sensor.a", "DEMO123_storage_unit_2_battery_pack_3_voltage"), ("sensor.b", "DEMO123_storage_unit_2_battery_pack_3_serial_number"), ("sensor.c", "DEMO456_storage_unit_1_battery_pack_1_state_of_capacity"), ("sensor.d", "DEMO123_storage_state_of_capacity")])
        self.assertEqual(result[("DEMO123",2,3)], {"voltage":"sensor.a", "serial_number":"sensor.b"})
        self.assertEqual(len(result), 2)
    def test_serial(self):
        for invalid in [None, "000000", "unknown", "unavailable", "-", "null"]:
            self.assertIsNone(m.serial(invalid))
        self.assertEqual(m.serial("DEMO123"), "DEMO123")
    def test_spread(self):
        self.assertEqual(m.spread("14.3", "16.1"), 1.8)
        self.assertIsNone(m.spread(20, 10))
        self.assertIsNone(m.spread(None, 10))
        self.assertIsNone(m.number("nan"))

if __name__ == "__main__":
    unittest.main()
