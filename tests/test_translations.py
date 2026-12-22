"""Static verification of bilingual V15 setup/options translations."""
import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]/"custom_components"/"v15_lastmanagement"
FIELDS = {
    "grid_sensor", "limit_kw", "reserve_kw", "reverse_sign", "stale_seconds",
    "load_switches", "home_connect_pause_buttons", "auto_restore", "restore_stable_seconds",
    "restore_min_off_seconds", "restore_margin_watts", "evcc_configured",
    "pv_start_configured", "restore_live_control_on_restart",
    "restore_pv_start_on_restart",
    "network_costs_configured", "dynamic_load_selection",
}
# Options: loads are config subentries; the threshold moved to the main form.
OPTION_FIELDS = (FIELDS - {"load_switches"}) | {"load_minimum_watts", "forecast_model"}


class TestFlowTranslations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.de = json.loads((ROOT/"translations"/"de.json").read_text())
        cls.en = json.loads((ROOT/"translations"/"en.json").read_text())
        cls.strings = json.loads((ROOT/"strings.json").read_text())

    def test_german_all_settings_have_labels_and_help(self):
        for section, step, fields in (("config", "user", FIELDS), ("options", "settings", OPTION_FIELDS)):
            with self.subTest(step=step):
                form = self.de[section]["step"][step]
                self.assertEqual(set(form["data"]), fields)
                self.assertEqual(set(form["data_description"]), fields)
                self.assertTrue(all(form["data"].values()))
                self.assertTrue(all(form["data_description"].values()))

    def test_english_all_settings_have_labels_and_help(self):
        for section, step, fields in (("config", "user", FIELDS), ("options", "settings", OPTION_FIELDS)):
            with self.subTest(step=step):
                form = self.en[section]["step"][step]
                self.assertEqual(set(form["data"]), fields)
                self.assertEqual(set(form["data_description"]), fields)

    def test_every_choice_is_translated_with_its_own_explanation(self):
        """No raw values such as "current" in a list; each choice explains itself."""
        source = (ROOT/"config_flow.py").read_text()
        self.assertNotIn('vol.In(["', source)
        choices = {"load_type": {"simple", "deferrable"},
                   "forecast_model": {"current", "trend"},
                   "network_costs_mode": {"draft2027", "manual"}}
        self.assertEqual(source.count("SelectSelector(SelectSelectorConfig("), len(choices))
        for content in (self.de, self.en, self.strings):
            self.assertEqual(set(content["selector"]), set(choices))
            for key, values in choices.items():
                options = content["selector"][key]["options"]
                self.assertEqual(set(options), values)
                self.assertTrue(all(" – " in text for text in options.values()))

    def test_second_page_contains_visible_explanation(self):
        for language, content in (("de", self.de), ("en", self.en)):
            for section in ("config", "options"):
                with self.subTest(language=language, section=section):
                    step = content[section]["step"]["restore"]
                    self.assertIn("{switches}", step["description"])
                    self.assertIn("W", step["title"])
                    self.assertGreater(len(step["description"]), 150)

    def test_evcc_page_has_bilingual_labels_and_descriptions(self):
        for language, content in (("de", self.de), ("en", self.en)):
            for section in ("config", "options"):
                with self.subTest(language=language, section=section):
                    step = content[section]["step"]["evcc"]
                    self.assertEqual(set(step["data"]), set(step["data_description"]))
                    self.assertGreaterEqual(len(step["data"]), 12)
                    self.assertGreater(len(step["description"]), 150)

    def test_pv_start_page_has_bilingual_labels_and_descriptions(self):
        required = {
            "pv_selected_program", "pv_start_arm", "pv_forecast_sensor",
            "pv_forecast_tomorrow_sensor",
            "pv_earliest", "pv_deadline", "pv_duration_minutes",
            "pv_minimum_wh", "pv_estimated_watts", "pv_margin_watts",
            "pv_stable_seconds",
        }
        for language, content in (("de", self.de), ("en", self.en)):
            for section in ("config", "options"):
                with self.subTest(language=language, section=section):
                    step = content[section]["step"]["pv_start"]
                    self.assertEqual(set(step["data"]), required)
                    self.assertEqual(set(step["data_description"]), required)
                    self.assertTrue(all(step["data"].values()))
                    self.assertTrue(all(step["data_description"].values()))

    def test_capacity_charge_configuration_is_localized(self):
        expected = {
            "network_costs_mode", "network_costs_region",
            "network_costs_first_cents", "network_costs_higher_cents",
            "network_costs_minimum_kw",
        }
        for language, translation in (("de", self.de), ("en", self.en)):
            for section in ("config", "options"):
                with self.subTest(language=language, section=section):
                    page = translation[section]["step"]["network_costs"]
                    self.assertEqual(set(page["data"]), expected)
                    self.assertEqual(set(page["data_description"]), expected)
                    self.assertGreater(len(page["description"]), 200)

    def test_locales_have_matching_structure(self):
        def keys(value):
            if isinstance(value, dict):
                return {k: keys(v) for k,v in value.items()}
            return None
        self.assertEqual(keys(self.de), keys(self.en))

    def test_english_source_matches_english_translation(self):
        self.assertEqual(self.strings, self.en)

    def test_dynamic_selected_switch_names_are_passed_to_both_forms(self):
        src = (ROOT/"config_flow.py").read_text()
        self.assertEqual(src.count('description_placeholders=restore_description_placeholders('), 2)
        tree = ast.parse(src)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'restore_description_placeholders')
        local = {}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])), 'flow_helper', 'exec'), local)
        self.assertEqual(local['restore_description_placeholders'](['switch.test_a', 'switch.test_b']), {
            'switches': '- `switch.test_a`\n- `switch.test_b`'
        })


if __name__ == '__main__':
    unittest.main()


class TestLoadFormTranslations3b(unittest.TestCase):
    def test_load_form_sections_complete_in_both_languages(self):
        root = ROOT
        files = {name: json.loads((root/"translations"/f"{name}.json").read_text())
                 for name in ("de", "en")}
        for name, content in files.items():
            load = content["config_subentries"]["load"]
            form = load["step"]["user"]
            self.assertEqual(set(form["data"]), {
                "switch_entity", "priority", "load_type", "power_sensor"})
            self.assertEqual(set(form["data"]), set(form["data_description"]))
            # Adding: page 2 "details"; editing: everything on one page.
            for step in ("details", "reconfigure"):
                with self.subTest(language=name, step=step):
                    form = load["step"][step]
                    self.assertEqual(set(form["data"]), set(form["data_description"]))
                    self.assertIn("{fallback}", form["description"])
                    self.assertEqual(set(form["sections"]), {"times", "energy_account", "fallback"})
                    for sec in form["sections"].values():
                        self.assertTrue(sec["name"])
                        self.assertEqual(set(sec["data"]), set(sec["data_description"]))
            self.assertLessEqual(set(load["step"]["user"]["data"]),
                                 set(load["step"]["reconfigure"]["data"]))
            self.assertEqual(set(content["selector"]["load_type"]["options"]),
                             {"simple", "deferrable"})
        de, en = (files[n]["config_subentries"]["load"] for n in ("de", "en"))
        self.assertEqual(set(de["error"]), set(en["error"]))
        self.assertEqual(de["step"]["details"]["sections"].keys(),
                         en["step"]["details"]["sections"].keys())
