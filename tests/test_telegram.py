import tempfile
import unittest

from app.telegram_bot import TelegramBot, chunk_text
from tests.mock_telegram import MockTelegram, message_update

OWNER = 111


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
            owner_id=OWNER,
            api_base=self.base,
            poll_timeout=1,
        )

    def tearDown(self):
        self.api.stop()
        self.tmp.cleanup()

    def test_bot_refuses_to_start_without_an_owner(self):
        for bad in (None, 0):
            with self.assertRaises(ValueError):
                TelegramBot(token="TEST", respond=self.responder, owner_id=bad, api_base=self.base)

    def test_owner_is_answered(self):
        self.bot.handle_update(message_update("اعمل فايل", user_id=OWNER, chat_id=OWNER))
        self.assertEqual(self.responder.calls, [(OWNER, "اعمل فايل")])
        self.assertIn("answer from agent", self.api.texts)

    def test_stranger_gets_their_id_and_nothing_else(self):
        self.bot.handle_update(message_update("let me in", user_id=999, chat_id=999))
        self.assertEqual(self.responder.calls, [])
        self.assertTrue(any("private" in t for t in self.api.texts))
        self.assertTrue(any("999" in t for t in self.api.texts))
        self.assertFalse(any("answer from agent" in t for t in self.api.texts))

    def test_first_message_does_not_grant_ownership(self):
        # The old behaviour: whoever messaged first became the owner. It must not.
        self.bot.handle_update(message_update("hi", user_id=999, chat_id=999))
        self.assertEqual(self.bot.allowed_user_ids, {OWNER})
        self.responder.calls.clear()
        self.bot.handle_update(message_update("hi", user_id=OWNER, chat_id=OWNER))
        self.assertEqual(self.responder.calls, [(OWNER, "hi")])

    def test_extra_allowed_ids_from_config(self):
        bot = TelegramBot(
            token="TEST",
            respond=self.responder,
            owner_id=OWNER,
            allowed_user_ids=frozenset({222}),
            api_base=self.base,
            poll_timeout=1,
        )
        self.assertEqual(bot.allowed_user_ids, {OWNER, 222})
        bot.handle_update(message_update("hello", user_id=222, chat_id=222))
        self.assertEqual(self.responder.calls, [(222, "hello")])

    def test_commands(self):
        self.bot.handle_update(message_update("/start", user_id=OWNER, update_id=2))
        self.assertTrue(any("الأجنت" in t for t in self.api.texts))
        self.bot.handle_update(message_update("/whoami", user_id=OWNER, update_id=3))
        self.assertTrue(any("user id: 111" in t for t in self.api.texts))
        self.bot.handle_update(message_update("/new", user_id=OWNER, update_id=4))
        self.assertIn((OWNER, "__reset__"), self.responder.calls)

    def test_non_text_message_gets_a_reply(self):
        update = message_update("", user_id=OWNER, update_id=5)
        update["message"].pop("text")
        self.bot.handle_update(update)
        self.assertTrue(any("only read text" in t for t in self.api.texts))

    def test_agent_crash_does_not_silence_the_bot(self):
        def boom(chat_id, text):
            raise RuntimeError("model exploded")

        self.bot.respond = boom
        self.bot.handle_update(message_update("hi", user_id=OWNER, update_id=6))
        self.assertTrue(any("model exploded" in t for t in self.api.texts))

    def test_poll_once_reads_updates(self):
        self.api.updates = [message_update("from polling", user_id=OWNER, update_id=7)]
        self.assertEqual(self.bot.poll_once(), 1)
        self.assertEqual(self.responder.calls, [(OWNER, "from polling")])

    def test_chunking_long_answers(self):
        pieces = chunk_text("x" * 9000)
        self.assertTrue(all(len(p) <= 4000 for p in pieces))
        self.assertEqual(sum(len(p) for p in pieces), 9000)
        self.assertGreater(len(pieces), 1)


if __name__ == "__main__":
    unittest.main()
