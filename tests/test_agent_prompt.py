import unittest

from app.agent import SYSTEM_PROMPT


class PromptBehaviourSpecTest(unittest.TestCase):
    def test_starts_work_without_asking_permission(self):
        self.assertIn("Start the work instead of asking permission", SYSTEM_PROMPT)
        self.assertIn("Stop only for what only he can do", SYSTEM_PROMPT)

    def test_checks_memory_before_asking(self):
        self.assertIn("Check your memory before you ask", SYSTEM_PROMPT)

    def test_one_blocking_question_and_real_counts(self):
        self.assertIn("the one question that", SYSTEM_PROMPT)
        self.assertIn("real counts", SYSTEM_PROMPT)
        self.assertIn("Never \"still working\"", SYSTEM_PROMPT)

    def test_says_plainly_when_something_failed(self):
        self.assertIn("say it plainly", SYSTEM_PROMPT)

    def test_egyptian_arabic_and_short(self):
        self.assertIn("Egyptian Arabic", SYSTEM_PROMPT)

    def test_http_fetch_before_browser(self):
        self.assertIn("try http_fetch first", SYSTEM_PROMPT)
        self.assertIn("Use browser_read only when", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
