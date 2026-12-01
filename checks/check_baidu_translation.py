"""Exercise registered Baidu translation with a mock transport and clock."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import providers
from study import MAX_TRANSLATION_CHARS, StudyStore, TranslationError


BAIDU = providers.TranslationSettings(provider="baidu", baidu_app_id="test-app-id", baidu_secret="test-private-key")


def json_reply(payload):
    return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


class BaiduTranslationChecks(unittest.TestCase):
    def setUp(self):
        start_time = patch.object(providers, "_baidu_last_request_start", None)
        start_time.start()
        self.addCleanup(start_time.stop)

    @patch("providers.build_opener")
    def test_validates_required_credentials_without_connecting(self, build_opener):
        providers.validate_settings(BAIDU)
        for config in (
            replace(BAIDU, baidu_app_id="  "),
            replace(BAIDU, baidu_secret=""),
        ):
            with self.subTest(config=config), self.assertRaisesRegex(TranslationError, "APP ID 和密钥"):
                providers.validate_settings(config)
        with self.assertRaisesRegex(TranslationError, "格式无效"):
            providers.validate_settings(replace(BAIDU, baidu_secret="key\nnext"))
        self.assertNotIn(BAIDU.baidu_app_id, repr(BAIDU))
        self.assertNotIn(BAIDU.baidu_secret, repr(BAIDU))
        build_opener.assert_not_called()

    @patch("providers.randbelow", return_value=722834)
    @patch("providers.build_opener")
    def test_https_post_signs_original_unicode_and_submits_only_focus(self, build_opener, _salt):
        opener = build_opener.return_value
        opener.open.return_value = json_reply({"trans_result": [{"dst": "咖啡"}, {"dst": "餐点"}]})
        term = "café & 茶"
        config = replace(BAIDU, baidu_app_id=f" {BAIDU.baidu_app_id} ", baidu_secret=f" {BAIDU.baidu_secret} ")
        result = providers.translate_selected("An unrelated document line.", config, None, focus=term)
        self.assertEqual(result, providers.TranslationResult("咖啡\n餐点", "baidu"))
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://fanyi-api.baidu.com/api/trans/vip/translate")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/x-www-form-urlencoded; charset=UTF-8")
        form = parse_qs(request.data.decode("ascii"))
        expected_sign = hashlib.md5(
            "test-app-idcafé & 茶722834test-private-key".encode("utf-8"), usedforsecurity=False
        ).hexdigest()
        self.assertEqual(form, {
            "q": [term], "from": ["en"], "to": ["zh"], "appid": [BAIDU.baidu_app_id],
            "salt": ["722834"], "sign": [expected_sign],
        })
        self.assertNotIn(BAIDU.baidu_secret.encode("ascii"), request.data)
        handler = build_opener.call_args.args[0]
        self.assertIsNone(handler.redirect_request(request, None, 307, "", {}, "https://elsewhere.example"))

    @patch("providers.build_opener")
    def test_standard_limit_is_in_characters_and_checked_before_request(self, build_opener):
        limit = providers.BAIDU_STANDARD_MAX_CHARS
        self.assertEqual(limit, 1000)
        with self.assertRaisesRegex(TranslationError, "1000 字符"):
            providers.translate_selected("a" * (limit + 1), BAIDU, None)
        with self.assertRaisesRegex(TranslationError, "无法编码"):
            providers.translate_selected("test\udcff", BAIDU, None)
        build_opener.assert_not_called()
        opener = build_opener.return_value
        opener.open.return_value = json_reply({"trans_result": [{"dst": "译文"}]})
        term = "a" * (limit - 1) + "学"
        self.assertEqual(providers.translate_selected(term, BAIDU, None).text, "译文")
        self.assertEqual(parse_qs(opener.open.call_args.args[0].data.decode("ascii"))["q"], [term])

    @patch("providers.time.sleep")
    @patch("providers.build_opener")
    def test_connection_probe_uses_one_provider_and_redacts_response_errors(self, build_opener, _sleep):
        config = replace(BAIDU, youdao_app_key="unused-app", youdao_secret="unused-secret", azure_key="unused-azure")
        model = Mock()
        opener = build_opener.return_value
        for response, pattern in (
            (json_reply({"error_code": "54001", "error_msg": BAIDU.baidu_secret}), "签名验证失败"),
            (json_reply({"error_code": 54003}), "频率受限"),
            (json_reply({"error_code": "54004"}), "余额不足"),
            (json_reply({"error_code": BAIDU.baidu_secret}), "未完成"),
            (json_reply({"trans_result": [{"dst": "学�"}]}), "无法正常显示"),
            (json_reply({"trans_result": [{}]}), "无法读取"),
            (json_reply({"trans_result": [{"dst": "English"}]}), "未返回中文"),
            (HTTPError("https://fanyi-api.baidu.com", 429, BAIDU.baidu_secret, {}, None), "频率或额度受限"),
            (TimeoutError(BAIDU.baidu_secret), "超时"),
        ):
            with self.subTest(error=pattern):
                opener.open.reset_mock()
                opener.open.side_effect = [response]
                with self.assertRaisesRegex(TranslationError, pattern) as result:
                    providers.test_provider(config, model)
                self.assertNotIn(BAIDU.baidu_secret, str(result.exception))
                opener.open.assert_called_once()
                request = opener.open.call_args.args[0]
                self.assertEqual(parse_qs(request.data.decode("ascii"))["q"], [providers.TEST_SENTENCE])
        model.ensure.assert_not_called()

    def test_baidu_throttles_concurrent_starts_without_delaying_other_providers(self):
        now = 50.0
        starts = []

        def sleep(delay):
            nonlocal now
            now += delay

        def request_json(request, provider):
            starts.append((now, request.full_url))
            if provider == "有道智云":
                return {"errorCode": "0", "translation": ["译文"]}
            return {"trans_result": [{"dst": "译文"}]}

        config = replace(BAIDU, provider="youdao", youdao_app_key="test-id", youdao_secret="test-secret")
        with (
            patch("providers.time.monotonic", side_effect=lambda: now),
            patch("providers.time.sleep", side_effect=sleep),
            patch("providers._request_json", side_effect=request_json),
            ThreadPoolExecutor(max_workers=3) as executor,
        ):
            results = list(executor.map(lambda _: providers.test_provider(BAIDU, None), range(3)))
            self.assertEqual(providers.test_provider(config, None).provider, "youdao")
        self.assertEqual([result.provider for result in results], ["baidu"] * 3)
        self.assertEqual([start for start, _ in starts], [50.0, 51.0, 52.0, 52.0])

    def test_saved_baidu_credentials_use_existing_dpapi_and_reopen(self):
        def fake_dpapi(data, *, encrypt):
            return b"mock-protected:" + data[::-1] if encrypt else data[len(b"mock-protected:"):][::-1]

        with closing(StudyStore(":memory:")) as store, patch("providers._dpapi", side_effect=fake_dpapi) as dpapi:
            providers.save_settings(store, BAIDU)
            payload = store.get_setting("translation_settings_v1")
            for key in ("baidu_app_id", "baidu_secret"):
                self.assertTrue(payload[key].startswith("dpapi:v1:"))
                self.assertNotIn(getattr(BAIDU, key), json.dumps(payload))
            self.assertEqual(dpapi.call_count, 2)
            self.assertEqual(providers.load_settings(store), BAIDU)
            self.assertEqual(dpapi.call_count, 4)
            store.set_setting("translation_settings_v1", {"provider": "mymemory"})
            self.assertEqual(providers.load_settings(store), providers.TranslationSettings(provider="mymemory"))

    @patch("providers.build_opener")
    def test_selected_youdao_limit_expands_and_legacy_limit_remains(self, build_opener):
        config = providers.TranslationSettings(provider="youdao", youdao_app_key="test-id", youdao_secret="test-secret")
        limit = providers.YOUDAO_MAX_CHARS
        self.assertEqual(limit, 5000)
        with self.assertRaisesRegex(TranslationError, "5000 字符"):
            providers.translate_selected("a" * (limit + 1), config, None)
        with self.assertRaisesRegex(TranslationError, str(MAX_TRANSLATION_CHARS)):
            providers.translate_external("a" * (MAX_TRANSLATION_CHARS + 1), config, None)
        build_opener.assert_not_called()
        opener = build_opener.return_value
        opener.open.return_value = json_reply({"errorCode": "0", "translation": ["译文"]})
        self.assertEqual(providers.translate_selected("a" * limit, config, None).provider, "youdao")
        opener.open.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
