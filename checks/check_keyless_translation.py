"""Exercise the public translation contract without sending text to the network."""

from contextlib import closing
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import providers
from study import StudyStore, TranslationError


PUBLIC = providers.TranslationSettings(provider="mymemory")


def reply(text="证据", **overrides):
    document = {"responseStatus": 200, "responseData": {"translatedText": text}}
    document.update(overrides)
    return io.BytesIO(json.dumps(document, ensure_ascii=False).encode("utf-8"))


class KeylessTranslationChecks(unittest.TestCase):
    def test_fresh_default_does_not_override_existing_profiles_or_legacy_model(self):
        with closing(StudyStore(":memory:")) as store:
            self.assertEqual(providers.TranslationSettings().provider, "ollama")
            self.assertEqual(providers.load_settings(store).provider, "ollama")
            self.assertEqual(providers.load_settings(store, default_provider="mymemory").provider, "mymemory")
            providers.save_settings(store, providers.TranslationSettings(provider="dictionary"))
            self.assertEqual(providers.load_settings(store, default_provider="mymemory").provider, "dictionary")
            providers.save_settings(store, PUBLIC)
            self.assertEqual(providers.load_settings(store), PUBLIC)
        with closing(StudyStore(":memory:")) as store:
            store.set_setting("model", "older-model:2b")
            config = providers.load_settings(store, default_provider="mymemory")
            self.assertEqual((config.provider, config.ollama_model), ("ollama", "older-model:2b"))

    @patch("providers.build_opener")
    def test_anonymous_https_get_sends_only_the_saved_word(self, build_opener):
        opener = build_opener.return_value
        opener.open.return_value = reply()
        model = Mock()
        config = replace(PUBLIC, youdao_app_key="never", youdao_secret="send", azure_key="unused")
        result = providers.translate_selected("This private line stays on this computer.", config, model,
                                              focus="birds & bees")
        self.assertEqual(result, providers.TranslationResult("证据", "mymemory"))
        model.ensure.assert_not_called()
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "api.mymemory.translated.net", "/get"))
        self.assertEqual(parse_qs(url.query), {"q": ["birds & bees"], "langpair": ["en|zh-CN"]})
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertIsNone(request.get_header("Authorization"))
        redirect_handler = build_opener.call_args.args[0]
        self.assertIsNone(redirect_handler.redirect_request(request, None, 302, "", {}, "http://another.example"))

    @patch("providers.build_opener")
    def test_single_segment_and_utf8_budget_are_checked_before_the_request(self, build_opener):
        for invalid in ("First.\nSecond.", "First.\r\n\r\nSecond.", "First.\u2029Second.", "First.\fSecond."):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(TranslationError, "一段"):
                providers.translate_selected(invalid, PUBLIC, None)
        with self.assertRaisesRegex(TranslationError, "500.*UTF-8"):
            providers.translate_selected("a" * 201 + "学" * 100, PUBLIC, None)
        build_opener.assert_not_called()

        opener = build_opener.return_value
        opener.open.return_value = reply("翻译成功")
        allowed = "a" * 200 + "学" * 100
        self.assertEqual(providers.translate_selected(allowed, PUBLIC, None).text, "翻译成功")
        submitted = parse_qs(urlsplit(opener.open.call_args.args[0].full_url).query)["q"][0]
        self.assertEqual(submitted, allowed)
        self.assertEqual(len(submitted.encode("utf-8")), 500)

    @patch("providers.build_opener")
    def test_connect_uses_only_fixed_sample_and_normalizes_common_formatting(self, build_opener):
        opener = build_opener.return_value
        opener.open.return_value = reply("<span class='t'>我在学&amp;练习</span><br>英语&#12290;")
        result = providers.test_provider(PUBLIC, None)
        request = opener.open.call_args.args[0]
        self.assertEqual(parse_qs(urlsplit(request.full_url).query)["q"], [providers.TEST_SENTENCE])
        self.assertEqual(result.text, "我在学&练习\n英语。")

    @patch("providers.build_opener")
    def test_quota_response_variants_and_timeout_never_try_another_service(self, build_opener):
        opener = build_opener.return_value
        model = Mock()
        cases = (
            reply(responseStatus=429),
            reply(responseStatus="403", responseDetails="Daily quota exceeded"),
            reply("MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY."),
            reply(quotaFinished=True),
            HTTPError("https://api.mymemory.translated.net/get?q=dummy", 429, "limited", {}, None),
        )
        for response in cases:
            with self.subTest(response=response):
                opener.open.reset_mock()
                opener.open.side_effect = [response]
                with self.assertRaisesRegex(TranslationError, "额度.*网页查词"):
                    providers.test_provider(PUBLIC, model)
                opener.open.assert_called_once()
        opener.open.reset_mock()
        opener.open.side_effect = TimeoutError
        with self.assertRaisesRegex(TranslationError, "连接超时"):
            providers.test_provider(PUBLIC, model)
        opener.open.assert_called_once()
        model.ensure.assert_not_called()

    @patch("providers.build_opener")
    def test_refuses_invalid_json_and_damaged_translations(self, build_opener):
        for value, error in (
            (io.BytesIO(b"<html>unavailable</html>"), "无法读取"),
            (io.BytesIO(b'{"broken":"\xff"}'), "无法读取"),
            (reply("证�"), "无法正常显示"),
            (reply("&lt;script&gt;伪译文&lt;/script&gt;"), "无法正常显示"),
            (reply("No Chinese here"), "未返回中文"),
            (reply(responseStatus="400", responseDetails="private traceback"), "未完成"),
        ):
            with self.subTest(error=error):
                build_opener.return_value.open.return_value = value
                with self.assertRaisesRegex(TranslationError, error) as outcome:
                    providers.test_provider(PUBLIC, None)
                self.assertNotIn("private traceback", str(outcome.exception))

    @patch("providers.build_opener")
    def test_web_dictionary_link_encodes_only_the_term_and_does_not_fetch(self, build_opener):
        url = urlsplit(providers.youdao_dictionary_url(" learn & practise "))
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "dict.youdao.com", "/result"))
        self.assertEqual(parse_qs(url.query), {"word": ["learn & practise"], "lang": ["en"]})
        with self.assertRaises(TranslationError):
            providers.youdao_dictionary_url("one\ntwo")
        build_opener.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
