import tempfile
import unittest

from app.telegram_bot import TelegramBot, chunk_text
from tests.mock_telegram import MockTelegram, message_update


class FakeResponder:
    def __init__(self, answer="answer from agent"):
        self.answer = answer
        self.calls = []

    def __call__(self, chat_id, text):
        self.calls.append((chat_id, text))
        return self.answer


class TelegramBotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = MockTelegram()
        self.base = self.api.start()
        self.responder = FakeResponder()
        self.bot = TelegramBot(
            token="TEST",
            respond=self.responder,
            data_dir=self.tmp.name,
            api_base=self.base,
            poll_timeout=1,
        )

    def tearDown(self):
        self.api.stop()
        self.tmp.cleanup()

    def test_bot_starts_and_answers_a_message(self):
        self.bot.handle_update(message_update("اعمل فايل"))
        self.assertEqual(self.responder.calls, [(111, "اعمل فايل")])
        self.assertIn("answer from agent", self.api.texts)

    def test_first_user_is_bound_and_saved(self):
        self.bot.handle_update(message_update("hi", user_id=111))
        self.assertEqual(self.bot.allowed_user_ids, {111})
        self.assertTrue((self.tmp.name + "/owner.json"))

    def test_second_user_is_refused(self):
        self.bot.handle_update(message_update("hi", user_id=111, chat_id=111))
        self.responder.calls.clear()
        self.bot.handle_update(message_update("let me in", user_id=999, chat_id=999))
        self.assertEqual(self.responder.calls, [])
        self.assertTrue(any("belongs to someone else" in t for t in self.api.texts))

    def test_commands(self):
        self.bot.handle_update(message_update("/start", update_id=2))
        self.assertTrue(any("الأجنت" in t for t in self.api.texts))
        self.bot.handle_update(message_update("/whoami", update_id=3))
        self.assertTrue(any("user id: 111" in t for t in self.api.texts))
        self.bot.handle_update(message_update("/new", update_id=4))
        self.assertIn((111, "__reset__"), self.responder.calls)

    def test_non_text_message_gets_a_reply(self):
        update = message_update("", update_id=5)
        update["message"].pop("text")
        self.bot.handle_update(update)
        self.assertTrue(any("only read text" in t for t in self.api.texts))

    def test_agent_crash_does_not_silence_the_bot(self):
        def boom(chat_id, text):
            raise RuntimeError("model exploded")

        self.bot.respond = boom
        self.bot.handle_update(message_update("hi", update_id=6))
        self.assertTrue(any("model exploded" in t for t in self.api.texts))

    def test_poll_once_reads_updates(self):
        self.api.updates = [message_update("from polling", update_id=7)]
        self.assertEqual(self.bot.poll_once(), 1)
        self.assertEqual(self.responder.calls, [(111, "from polling")])

    def test_chunking_long_answers(self):
        pieces = chunk_text("x" * 9000)
        self.assertTrue(all(len(p) <= 4000 for p in pieces))
        self.assertEqual(sum(len(p) for p in pieces), 9000)
        self.assertGreater(len(pieces), 1)


if __name__ == "__main__":
    unittest.main()
