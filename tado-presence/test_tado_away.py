import unittest

from tado_away import action_for, presence_from_devices, room_needs_off


def phone(name, owner, at_home=None, stale=False, geo=True):
    device = {"name": name, "ownerName": owner, "settings": {"geoTrackingEnabled": geo}}
    if at_home is None:
        return device
    device["location"] = {"atHome": at_home, "stale": stale}
    return device


class PresenceTests(unittest.TestCase):
    def test_any_fresh_phone_at_home_counts_as_home(self):
        devices = [
            phone("iPhone 17", "Bas", at_home=False),
            phone("iPhone 13 Pro", "Bas", at_home=True),
            phone("iPhone 14", "Annejet", at_home=False, geo=False),
        ]
        presence, _labels = presence_from_devices(devices, "Bas")
        self.assertEqual(presence, "home")

    def test_all_fresh_phones_away(self):
        devices = [
            phone("iPhone 17", "Bas", at_home=False),
            phone("iPhone 13 Pro", "Bas", at_home=False),
        ]
        presence, _labels = presence_from_devices(devices, "Bas")
        self.assertEqual(presence, "away")

    def test_stale_phone_blocks_away(self):
        devices = [
            phone("iPhone 17", "Bas", at_home=False),
            phone("iPhone 13 Pro", "Bas", at_home=False, stale=True),
        ]
        presence, _labels = presence_from_devices(devices, "Bas")
        self.assertEqual(presence, "unknown")

    def test_other_people_are_ignored(self):
        devices = [phone("iPhone 14", "Annejet", at_home=True)]
        presence, labels = presence_from_devices(devices, "Bas")
        self.assertEqual(presence, "unknown")
        self.assertEqual(labels, [])

    def test_geo_off_is_ignored(self):
        devices = [phone("iPhone 17", "Bas", geo=False)]
        presence, _labels = presence_from_devices(devices, "Bas")
        self.assertEqual(presence, "unknown")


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
