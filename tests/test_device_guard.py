"""Device-side fallback for Tasmota: rule slots, timers, conflicts."""
import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / "custom_components/v15_lastmanagement/device_guard.py"
spec = importlib.util.spec_from_file_location("v15_device_guard", PATH)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

BUTTON = ("ON button1#state=10 DO power1 2 ENDON ON button1#state=12 DO power1 ENDON "
          "ON button1#state=3 DO reset 2 ENDON On Time#Minute|15 do SaveData endon;")


def rules(*texts, enabled=True):
    return {n: {"enabled": enabled and bool(t), "text": t} for n, t in enumerate(texts, start=1)}


class TestPlan(unittest.TestCase):
    def test_free_slot_and_owner_rule_untouched(self):
        self.assertEqual(guard.plan_rule(rules(BUTTON, "", ""), 1),
                         {"slot": 2, "lease": 7, "limit": 8, "write": True})

    def test_existing_own_rule_is_kept(self):
        ours = guard.rule_text(1, 7, 8)
        plan = guard.plan_rule(rules(BUTTON, "", ours), 1)
        self.assertEqual((plan["slot"], plan["write"]), (3, False))
        found = rules(BUTTON, "", ours)
        found[3]["enabled"] = False
        self.assertTrue(guard.plan_rule(found, 1)["write"])

    def test_first_version_of_the_rule_is_upgraded(self):
        old = "ON Rules#Timer=7 DO Power1 ON ENDON ON Rules#Timer=8 DO Power1 ON ENDON"
        self.assertEqual(guard.plan_rule(rules(BUTTON, old, ""), 1),
                         {"slot": 2, "lease": 7, "limit": 8, "write": True})
        self.assertEqual(guard.rule_conflicts(guard.rule_text(1, 7, 8), 1), [])

    def test_no_slot(self):
        self.assertIsNone(guard.plan_rule(rules("a", "b", "c"), 1))

    def test_timers_of_other_rules_are_avoided(self):
        other = "ON Power1#State=1 DO RuleTimer8 60 ENDON ON Rules#Timer=8 DO Var1 1 ENDON"
        plan = guard.plan_rule(rules(other, "", ""), 1)
        self.assertEqual((plan["lease"], plan["limit"]), (6, 7))
        # Own rule from before, but its timer is now used by the owner: replaced.
        plan = guard.plan_rule(rules(other, guard.rule_text(1, 7, 8), ""), 1)
        self.assertEqual((plan["slot"], plan["lease"], plan["limit"], plan["write"]), (2, 6, 7, True))
        self.assertIsNone(guard.plan_rule(
            rules(" ".join(f"ON x#{n} DO RuleTimer{n} 1 ENDON" for n in range(1, 8)), "", ""), 1))

    def test_second_relay_gets_its_own_rule_and_timers(self):
        plan = guard.plan_rule(rules(guard.rule_text(1, 7, 8), "", ""), 2)
        self.assertEqual((plan["slot"], plan["lease"], plan["limit"]), (2, 5, 6))

    def test_limit_seconds(self):
        self.assertEqual(guard.limit_seconds(30), 1920)
        self.assertEqual(guard.limit_seconds(1440), 0)   # longer than a rule timer can count
        self.assertEqual(guard.limit_seconds(None), 0)


class TestReplies(unittest.TestCase):
    def test_ids_topics_and_rule_formats(self):
        self.assertEqual(guard.parse_unique_id("DC0675442550_switch_relay_0"), ("DC0675442550", 1))
        self.assertIsNone(guard.parse_unique_id("plug-2"))
        self.assertEqual(guard.topics({"t": "x", "ft": "%prefix%/%topic%/", "tp": ["cmnd", "stat", "tele"]}),
                         ("cmnd/x/", "stat/x/"))
        self.assertIsNone(guard.topics({"t": "x"}))
        new = {"Rule1": {"State": "ON", "Rules": "a  b"}}
        self.assertEqual(guard.parse_rule(new, 1), {"enabled": True, "text": "a b"})
        self.assertEqual(guard.parse_rule({"Rule1": "OFF", "Free": 511, "Rules": ""}, 1),
                         {"enabled": False, "text": ""})
        self.assertIsNone(guard.parse_rule(None, 1))
        self.assertIsNone(guard.parse_rule({}, 1))


class TestFindings(unittest.TestCase):
    def kinds(self, *args, **kw):
        return [kind for kind, _ in guard.findings(1, *args, **kw)]

    def test_button_rule_and_own_rule_are_fine(self):
        self.assertEqual(self.kinds(rules(BUTTON, guard.rule_text(1, 7, 8), ""), power_on_state=1), [])

    def test_rule_that_switches_on_its_own(self):
        text = BUTTON + " ON Time#Minute=360 DO Backlog Delay 5; Power1 0 ENDON"
        found = guard.findings(1, rules(text, "", ""))
        self.assertEqual([k for k, _ in found], ["rule_conflict"])
        self.assertIn("Time#Minute=360", found[0][1])
        self.assertNotIn("button1", found[0][1])
        self.assertEqual(self.kinds(rules(text, "", "", enabled=False)), [])

    def test_other_relay_and_messages_to_others(self):
        self.assertEqual(self.kinds(rules("ON x#y DO Power2 1 ENDON", "", "")), [])
        self.assertEqual(self.kinds(rules("ON x#y DO Publish cmnd/other/POWER ON ENDON", "", "")), [])
        self.assertEqual(self.kinds(rules("ON x#y DO Power 1 ENDON", "", "")), ["rule_conflict"])

    def test_timer_pulsetime_power_on_state(self):
        timers = {"Timers": "ON", "Timer1": {"Enable": 1, "Time": "06:00", "Output": 1},
                  "Timer2": {"Enable": 1, "Time": "07:00", "Output": 2}}
        self.assertEqual(guard.findings(1, {}, timers=timers), [("timer_conflict", "Timer1 06:00")])
        self.assertEqual(self.kinds({}, timers={**timers, "Timers": "OFF"}), [])
        self.assertEqual(self.kinds({}, pulsetime={"Set": 130, "Remaining": 0}, power_on_state=3),
                         ["pulsetime", "power_on_state"])

    def test_scripts(self):
        self.assertEqual(self.kinds({}, script_switches=True), ["script"])
        self.assertEqual(self.kinds({}, watchdog={"max_off_min": 40}, max_off_min=30), [])
        self.assertEqual(self.kinds({}, watchdog={"max_off_min": 0}, max_off_min=30), [])
        self.assertEqual(self.kinds({}, watchdog={"max_off_min": 60}, max_off_min=120), ["watchdog_short"])
        self.assertEqual(self.kinds({}, watchdog={"max_off_min": 60, "outdated": True}), ["watchdog_outdated"])

    def test_ignored_notice_returns_only_when_it_changes(self):
        first = guard.finding_id("switch.a", "rule_conflict", "x")
        self.assertEqual(first, guard.finding_id("switch.a", "rule_conflict", "x"))
        self.assertNotEqual(first, guard.finding_id("switch.a", "rule_conflict", "y"))


if __name__ == "__main__":
    unittest.main()
