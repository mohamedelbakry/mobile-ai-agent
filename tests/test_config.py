import unittest

from app.config import PROVIDER_PRESETS, Settings


class ConfigTests(unittest.TestCase):
    def test_defaults_point_at_a_working_provider(self):
        settings = Settings.from_env({})
        self.assertEqual(settings.provider, "groq")
        self.assertTrue(settings.base_url.startswith("https://"))
        self.assertTrue(settings.model)
        self.assertEqual(settings.chat_path, "/chat/completions")
        self.assertTrue(settings.native_tools)

    def test_missing_key_is_reported(self):
        self.assertTrue(any("API_KEY" in p for p in Settings.from_env({}).problems()))

    def test_key_clears_the_problem(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "groq", "MODEL_API_KEY": "abc"})
        self.assertEqual(settings.problems(), [])

    def test_every_preset_is_complete(self):
        for name, preset in PROVIDER_PRESETS.items():
            with self.subTest(provider=name):
                self.assertIn("base_url", preset)
                if name != "custom":
                    self.assertTrue(preset["base_url"].startswith("https://"))
                    self.assertTrue(preset["model"])

    def test_gemini_and_openrouter_switch(self):
        gem = Settings.from_env({"MODEL_PROVIDER": "gemini", "MODEL_API_KEY": "k"})
        self.assertIn("generativelanguage.googleapis.com", gem.base_url)
        orx = Settings.from_env({"MODEL_PROVIDER": "openrouter", "MODEL_API_KEY": "k"})
        self.assertIn("openrouter.ai", orx.base_url)

    def test_custom_provider_needs_explicit_url(self):
        settings = Settings.from_env(
            {"MODEL_PROVIDER": "custom", "MODEL_BASE_URL": "http://localhost:11434/v1",
             "MODEL_NAME": "qwen2.5", "MODEL_API_KEY": "ollama"}
        )
        self.assertEqual(settings.base_url, "http://localhost:11434/v1")
        self.assertEqual(settings.model, "qwen2.5")

    def test_allowlist_parsing(self):
        settings = Settings.from_env({"TELEGRAM_ALLOWED_USER_IDS": "111, 222 333"})
        self.assertEqual(settings.allowed_user_ids, frozenset({111, 222, 333}))

    def test_shell_is_off_by_default(self):
        self.assertFalse(Settings.from_env({}).enable_shell)
        self.assertTrue(Settings.from_env({"ENABLE_SHELL": "true"}).enable_shell)

    def test_owner_id_parsing(self):
        self.assertIsNone(Settings.from_env({}).owner_id)
        self.assertEqual(Settings.from_env({"TELEGRAM_OWNER_ID": "123456"}).owner_id, 123456)
        self.assertIsNone(Settings.from_env({"TELEGRAM_OWNER_ID": "abc"}).owner_id)

    def test_telegram_fails_closed_without_owner(self):
        problems = Settings.from_env({"TELEGRAM_BOT_TOKEN": "t"}).telegram_problems()
        self.assertTrue(any("TELEGRAM_OWNER_ID" in p for p in problems))
        ok = Settings.from_env({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_OWNER_ID": "5"})
        self.assertEqual(ok.telegram_problems(), [])

    def test_paths_and_limits(self):
        settings = Settings.from_env({"DATA_DIR": "/srv/agent", "MAX_STEPS": "5", "SHELL_TIMEOUT": "9"})
        self.assertEqual(settings.max_steps, 5)
        self.assertEqual(settings.shell_timeout, 9)
        self.assertEqual(str(settings.workspace_dir), "/srv/agent/workspace")


if __name__ == "__main__":
    unittest.main()
