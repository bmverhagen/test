import unittest

from tado_away import action_for, presence_from_devices, room_needs_off


def phone(name, owner, at_home=None, stale=False, geo=True):
    device = {"name": name, "ownerName": owner, "settings": {"geoTrackingEnabled": geo}}
    if at_home is None and not stale:
        return device
    device["location"] = {"atHome": at_home, "stale": stale}
    return device


class PresenceTests(unittest.TestCase):
    def test_both_away_turns_the_house_away(self):
        devices = [
            phone("iPhone 14", "Annejet Warmenhoven", at_home=False),
            phone("iPhone 13 Pro", "Bas Verhagen", at_home=False),
            phone("iPhone 17", "Bas Verhagen", at_home=True),
        ]
        presence, labels = presence_from_devices(devices)
        self.assertEqual(presence, "away")
        self.assertTrue(any("genegeerd" in label for label in labels))

    def test_iphone_17_at_home_does_not_keep_the_heating_on(self):
        devices = [
            phone("iPhone 14", "Annejet Warmenhoven", at_home=False),
            phone("iPhone 13 Pro", "Bas Verhagen", at_home=False),
            phone("iPhone 17", "Bas Verhagen", at_home=True),
        ]
        self.assertEqual(presence_from_devices(devices)[0], "away")

    def test_annejet_home_keeps_heating(self):
        devices = [
            phone("iPhone 14", "Annejet Warmenhoven", at_home=True),
            phone("iPhone 13 Pro", "Bas Verhagen", at_home=False),
            phone("iPhone 17", "Bas Verhagen", at_home=False),
        ]
        self.assertEqual(presence_from_devices(devices)[0], "home")

    def test_iphone_13_home_keeps_heating(self):
        devices = [
            phone("iPhone 14", "Annejet Warmenhoven", at_home=False),
            phone("iPhone 13 Pro", "Bas Verhagen", at_home=True),
        ]
        self.assertEqual(presence_from_devices(devices)[0], "home")

    def test_stale_required_phone_does_not_count_as_away(self):
        devices = [
            phone("iPhone 14", "Annejet Warmenhoven", at_home=False, stale=True),
            phone("iPhone 13 Pro", "Bas Verhagen", at_home=False),
        ]
        self.assertEqual(presence_from_devices(devices)[0], "unknown")

    def test_missing_annejet_is_unknown(self):
        devices = [phone("iPhone 13 Pro", "Bas Verhagen", at_home=False)]
        self.assertEqual(presence_from_devices(devices)[0], "unknown")


class ActionTests(unittest.TestCase):
    def test_first_sight_at_home_changes_nothing(self):
        self.assertEqual(action_for("home", None), "none")

    def test_staying_home_changes_nothing(self):
        self.assertEqual(action_for("home", "home"), "none")

    def test_leaving_turns_heating_off(self):
        self.assertEqual(action_for("away", "home"), "off")
        self.assertEqual(action_for("away", None), "off")

    def test_staying_away_keeps_heating_off(self):
        self.assertEqual(action_for("away", "away"), "off")

    def test_coming_home_resumes_schedule(self):
        self.assertEqual(action_for("home", "away"), "resume")

    def test_unknown_location_changes_nothing(self):
        self.assertEqual(action_for("unknown", "away"), "none")
        self.assertEqual(action_for("unknown", "home"), "none")


class RoomTests(unittest.TestCase):
    def test_manual_off_is_left_alone(self):
        room = {"setting": {"power": "OFF"}, "manualControlTermination": {"type": "MANUAL"}}
        self.assertFalse(room_needs_off(room))

    def test_off_until_next_block_is_forced_off(self):
        room = {"setting": {"power": "OFF"}, "manualControlTermination": {"type": "NEXT_TIME_BLOCK"}}
        self.assertTrue(room_needs_off(room))

    def test_heating_on_is_turned_off(self):
        room = {"setting": {"power": "ON", "temperature": {"value": 19}}, "manualControlTermination": {"type": "MANUAL"}}
        self.assertTrue(room_needs_off(room))


if __name__ == "__main__":
    unittest.main()
