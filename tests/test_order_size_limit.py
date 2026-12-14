"""The order sent never exceeds the notional Koulis approved (Thymios F5, owner's yes 2026-12-14).

alpaca_request is the network boundary and is replaced in every test: nothing here reaches Alpaca."""
from __future__ import annotations

import unittest
from unittest import mock

import alpaca_paper_trader


class OrderSizeLimitTests(unittest.TestCase):
    def submit(self, *, price: object, direction: str = "short", fractionable: bool = True, notional: float = 250.0):
        """Returns (result or None, error text or None, the orders posted)."""
        posted: list[dict] = []

        def broker(method, path, payload=None, **_):
            if method == "POST":
                posted.append(payload)
                return {"id": "", "status": "accepted", **payload}
            if "/trades/latest" in path:
                return {"trade": {} if price is None else {"p": price}}
            if "/assets/" in path:
                return {"tradable": True, "shortable": True, "easy_to_borrow": True, "fractionable": fractionable}
            raise AssertionError(f"unexpected request {method} {path}")

        with mock.patch.object(alpaca_paper_trader, "alpaca_request", side_effect=broker), \
                mock.patch.object(alpaca_paper_trader, "require_regular_market_open", return_value={"is_open": True}):
            try:
                result = alpaca_paper_trader.submit_paper_order(
                    "yankos", {"ticker": "ABC", "trade_direction": direction}, notional,
                    refresh_attempts=0, refresh_wait_seconds=0, approved_intent_id="intent_12345678")
            except RuntimeError as exc:
                return None, str(exc), posted
        return result, None, posted

    def test_one_share_above_the_approved_amount_is_not_sent(self) -> None:
        _, error, posted = self.submit(price=479.0)
        self.assertEqual(posted, [])
        self.assertIn("order_exceeds_approved_notional", error)

    def test_a_long_that_cannot_be_fractional_follows_the_same_limit(self) -> None:
        _, error, posted = self.submit(price=250.01, direction="long", fractionable=False)
        self.assertEqual(posted, [])
        self.assertIn("order_exceeds_approved_notional", error)

    def test_an_unknown_price_sends_no_order(self) -> None:
        for price in (None, 0, -5.0, "", float("nan"), float("inf")):
            with self.subTest(price=price):
                _, error, posted = self.submit(price=price)
                self.assertEqual(posted, [])
                self.assertIn("unknown_price", error or "")

    def test_whole_shares_within_the_amount_are_sent_as_before(self) -> None:
        for price, qty in ((250.0, "1"), (100.0, "2"), (9.99, "25")):
            with self.subTest(price=price):
                result, error, posted = self.submit(price=price)
                self.assertIsNone(error)
                self.assertEqual([order["qty"] for order in posted], [qty])
                self.assertEqual(result["sizing_mode"], "qty")

    def test_a_fractional_long_is_still_sent_by_amount_at_any_price(self) -> None:
        _, error, posted = self.submit(price=None, direction="long")
        self.assertIsNone(error)
        self.assertEqual([order["notional"] for order in posted], ["250.00"])


if __name__ == "__main__":
    unittest.main()
