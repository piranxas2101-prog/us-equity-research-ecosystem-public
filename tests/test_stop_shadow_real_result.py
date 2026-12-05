import unittest
from stop_shadow import real_result

class TestRealResult(unittest.TestCase):
    def test_closed_long_with_fill(self):
        position = {"entry_price": 100, "direction": "long", "exit_order_id": "123"}
        fills = {"123": 103}
        self.assertEqual(real_result(position, fills), (3.0, 'fill'))

    def test_closed_long_without_fill(self):
        position = {"entry_price": 100, "direction": "long", "exit_order_id": "123", "exit_plpc": -0.02}
        fills = {"123": None}
        self.assertEqual(real_result(position, fills), (-2.0, 'decision'))

    def test_closed_short_with_fill(self):
        position = {"entry_price": 100, "direction": "short", "exit_order_id": "123"}
        fills = {"123": 95}
        self.assertEqual(real_result(position, fills), (5.0, 'fill'))

    def test_no_fill_and_no_exit_plpc(self):
        position = {"entry_price": 100, "direction": "long"}
        fills = {"123": None}
        self.assertEqual(real_result(position, fills), (None, None))

if __name__ == '__main__':
    unittest.main()
