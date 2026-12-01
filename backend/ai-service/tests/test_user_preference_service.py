import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.user_preference_service import UserPreferenceService


class TestUserPreferenceService(unittest.TestCase):
    def test_empty_guest_returns_empty_confidence_and_missing_dimensions(self):
        service = UserPreferenceService()
        profile = asyncio.run(service.build_preferences(user_id=None, guest_context=None))

        self.assertEqual(profile.confidence_level, "empty")
        self.assertEqual(profile.data_sources_used, [])
        self.assertIn("style", profile.missing_dimensions)
        self.assertIn("fit_length", profile.missing_dimensions)
        self.assertIn("color", profile.missing_dimensions)

    def test_guest_with_short_skirt_searches_avoids_long(self):
        service = UserPreferenceService()
        guest_ctx = {
            "recent_searches": [
                {"keyword": "váy ngắn chữ a", "filters": {"colors": ["Đen"]}},
                {"keyword": "chân váy ngắn năng động", "filters": {}},
            ],
            "wishlist_names": ["Chân váy mini xếp ly năng động"],
        }
        profile = asyncio.run(service.build_preferences(user_id=None, guest_context=guest_ctx))

        self.assertIn("ngan", profile.preferred_lengths)
        self.assertEqual(profile.avoided_traits.get("lengths"), ["dai"])
        self.assertIn("nang_dong", profile.preferred_styles)
        self.assertIn("Đen", profile.preferred_colors)
        self.assertIn(profile.confidence_level, ("medium", "high"))

    def test_logged_in_user_aggregates_profile_orders_wishlist_searches(self):
        service = UserPreferenceService()
        with (
            patch.object(service, "_fetch_profile_sync", return_value={"gender": "Nữ", "dob": "2000-05-10"}),
            patch.object(
                service,
                "_fetch_recent_orders_sync",
                return_value=[
                    {
                        "order_id": "o1",
                        "status": "completed",
                        "order_items": [
                            {
                                "product_id": "P1",
                                "product_name": "Đầm xòe hoa nhí",
                                "size": "Size 4",
                                "color": "Trắng",
                                "unit_price": 550000,
                                "quantity": 1,
                            }
                        ],
                    }
                ],
            ),
            patch.object(
                service,
                "_fetch_wishlist_sync",
                return_value=[
                    {
                        "product_id": "P2",
                        "product_name": "Chân váy ngắn xếp ly",
                        "description": "Chất liệu voan nhẹ, phong cách nữ tính",
                        "discount_price": 420000,
                        "categories": {"name": "Chân váy"},
                    }
                ],
            ),
            patch.object(
                service,
                "_fetch_search_history_sync",
                return_value=[
                    {"keyword": "váy ngắn đi chơi", "filters_json": {"colors": ["Trắng"]}},
                ],
            ),
        ):
            profile = asyncio.run(service.build_preferences(user_id="acc-123"))

        self.assertEqual(profile.gender, "Nữ")
        self.assertEqual(profile.confidence_level, "high")
        self.assertIn("profile", profile.data_sources_used)
        self.assertIn("orders", profile.data_sources_used)
        self.assertIn("wishlist", profile.data_sources_used)
        self.assertIn("search_history", profile.data_sources_used)
        self.assertIn("ngan", profile.preferred_lengths)
        self.assertIn("Size 4", profile.usual_sizes)
        self.assertIsNotNone(profile.price_range)


if __name__ == "__main__":
    unittest.main()
