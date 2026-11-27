"""Verify the reading window's single-provider translation and profile contract."""

from contextlib import closing
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs
from urllib.request import ProxyHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import providers
from study import DEFAULT_MODEL, StudyStore, TranslationError


def json_response(value):
    return io.BytesIO(json.dumps(value).encode("utf-8"))


def compatible():
    return providers.TranslationSettings(
        provider="compatible", compatible_base_url="https://translator.example/v1",
        compatible_model="test-model", compatible_key="sample-credential",
    )


class TranslationSettingsChecks(unittest.TestCase):
    def test_load_legacy_model_and_malformed_profile(self):
        with closing(StudyStore(":memory:")) as store:
            self.assertEqual(providers.load_settings(store).ollama_model, DEFAULT_MODEL)
            store.set_setting("model", "old-local:2b")
            store.set_setting("translation_settings_v1", {"provider": ["bad"], "ollama_model": 5})
            self.assertEqual(providers.load_settings(store), providers.TranslationSettings(ollama_model="old-local:2b"))

    @patch("providers._dpapi")
    def test_profile_encrypts_and_round_trips_credentials(self, dpapi):
        dpapi.side_effect = lambda data, *, encrypt: data[::-1]
        config = replace(compatible(), youdao_app_key="sample-id", youdao_secret="sample-secret", azure_key="sample-azure")
        with closing(StudyStore(":memory:")) as store:
            providers.save_settings(store, config)
            saved = store.get_setting("translation_settings_v1")
            for name in ("youdao_app_key", "youdao_secret", "azure_key", "compatible_key"):
                self.assertTrue(saved[name].startswith("dpapi:v1:"))
                self.assertNotIn(getattr(config, name), repr(config))
                self.assertNotIn(getattr(config, name), json.dumps(saved))
            self.assertEqual(providers.load_settings(store), config)
            dpapi.side_effect = providers.SecretError("另一个用户")
            loaded = providers.load_settings(store)
            self.assertEqual(loaded.provider, "compatible")
            self.assertEqual(loaded.compatible_key, "")
            self.assertEqual(loaded.compatible_base_url, config.compatible_base_url)

    @patch("providers._dpapi", side_effect=providers.SecretError("当前账户无法加密"))
    def test_cancel_write_if_dpapi_fails(self, _dpapi):
        with closing(StudyStore(":memory:")) as store:
            providers.save_settings(store, providers.TranslationSettings(provider="dictionary"))
            with self.assertRaises(providers.SecretError):
                providers.save_settings(store, compatible())
            self.assertEqual(providers.load_settings(store).provider, "dictionary")

    def test_validate_required_fields_and_safe_addresses(self):
        for provider, message in (("youdao", "应用 ID"), ("azure", "密钥"), ("compatible", "Base URL")):
            with self.subTest(provider=provider), self.assertRaisesRegex(TranslationError, message):
                providers.validate_settings(providers.TranslationSettings(provider=provider))
        for url in (
            "http://remote.example/v1",
            "https://api.example/v1?key=123",
            "https://user:pass@api.example/v1",
            "https://api.example\r\n.attacker.invalid",
            "http://127.0.0.1:99999/v1",
            "file://local/server",
        ):
            with self.subTest(url=url), self.assertRaises(TranslationError):
                providers.validate_settings(replace(compatible(), compatible_base_url=url))
        with self.assertRaisesRegex(TranslationError, "密钥格式"):
            providers.validate_settings(replace(compatible(), compatible_key="test\r\nAuthorization: token"))
        for url in ("http://localhost:1234/v1", "http://127.0.0.1:1234/v1", "http://[::1]:1234/v1"):
            providers.validate_settings(replace(compatible(), compatible_base_url=url, compatible_key=""))
        with self.assertRaisesRegex(TranslationError, "下载到本机"):
            providers.validate_settings(providers.TranslationSettings(ollama_model="demo:cloud"))

    @patch("providers.build_opener")
    def test_selected_word_only_sends_the_word_to_cloud(self, build_opener):
        opener = build_opener.return_value
        opener.open.return_value = json_response({"errorCode": "0", "translation": ["证据"]})
        config = providers.TranslationSettings(
            provider="youdao", youdao_app_key="test", youdao_secret="test-secret", azure_key="unused",
        )
        local_model = Mock()
        result = providers.translate_selected("Details of a private document.", config, local_model, focus="evidence")
        self.assertEqual(result, providers.TranslationResult("证据", "youdao"))
        request = opener.open.call_args.args[0]
        self.assertEqual(parse_qs(request.data.decode())["q"], ["evidence"])
        self.assertNotIn(b"private", request.data)
        local_model.ensure.assert_not_called()

    @patch("providers.build_opener")
    def test_compatible_uses_base_url_and_posts_standard_chat_body(self, build_opener):
        expected_endpoint = "https://translator.example/v1/chat/completions"
        opener = build_opener.return_value
        for url in ("https://translator.example", "https://translator.example/v1/",
                    "https://translator.example/v1/chat/completions"):
            with self.subTest(url=url):
                opener.open.return_value = json_response({
                    "choices": [{"message": {"content": "我正在学英语。"}, "finish_reason": "stop"}],
                })
                config = replace(compatible(), compatible_base_url=url)
                result = providers.test_provider(config, None)
                request = opener.open.call_args.args[0]
                self.assertEqual(result.provider, "compatible")
                self.assertEqual(request.full_url, expected_endpoint)
                self.assertEqual(request.get_header("Authorization"), "Bearer sample-credential")
                self.assertEqual(request.get_method(), "POST")
                body = json.loads(request.data)
                self.assertEqual(body["model"], config.compatible_model)
                self.assertFalse(body["stream"])
                self.assertEqual(body["messages"][1], {"role": "user", "content": providers.TEST_SENTENCE})
        redirect = build_opener.call_args.args[0]
        self.assertIsNone(redirect.redirect_request(None, None, 307, "", {}, "https://another.example"))

    @patch("providers.build_opener")
    def test_loopback_skips_network_proxy_and_auth_is_optional(self, build_opener):
        build_opener.return_value.open.return_value = json_response({
            "choices": [{"message": {"content": "我正在学英语。"}, "finish_reason": "stop"}],
        })
        config = replace(compatible(), compatible_base_url="http://127.0.0.1:1234", compatible_key="")
        providers.test_provider(config, None)
        self.assertTrue(any(isinstance(handler, ProxyHandler) and not handler.proxies
                            for handler in build_opener.call_args.args))
        request = build_opener.return_value.open.call_args.args[0]
        self.assertIsNone(request.get_header("Authorization"))

    @patch("providers.build_opener")
    def test_connect_test_never_falls_back_and_errors_are_redacted(self, build_opener):
        local_model = Mock()
        config = replace(compatible(), youdao_app_key="test", youdao_secret="unused", azure_key="unused")
        with self.assertRaisesRegex(TranslationError, "无需连接"):
            providers.test_provider(replace(config, provider="dictionary"), local_model)
        build_opener.assert_not_called()
        with self.assertRaisesRegex(TranslationError, "请选择|请在设置"):
            providers.translate_selected("Whole sentence.", replace(config, provider="dictionary"), local_model)
        build_opener.assert_not_called()
        error = HTTPError(config.compatible_base_url, 401, config.compatible_key, {}, None)
        build_opener.return_value.open.side_effect = error
        with self.assertRaisesRegex(TranslationError, "鉴权失败") as failure:
            providers.test_provider(config, local_model)
        self.assertNotIn(config.compatible_key, str(failure.exception))
        build_opener.return_value.open.assert_called_once()
        local_model.ensure.assert_not_called()

    @patch("providers.build_opener")
    def test_compatible_rejects_truncated_translation(self, build_opener):
        build_opener.return_value.open.return_value = json_response({
            "choices": [{"message": {"content": "我正在"}, "finish_reason": "length"}],
        })
        with self.assertRaisesRegex(TranslationError, "截断"):
            providers.test_provider(compatible(), None)

    @patch("providers.translate", return_value="证据")
    def test_local_word_translation_keeps_its_context(self, translate):
        local_model = Mock()
        local_model.ensure.return_value = "local:test"
        config = providers.TranslationSettings(provider="ollama", ollama_model="local:test")
        result = providers.translate_selected("We gathered evidence.", config, local_model, focus="evidence")
        self.assertEqual(result.provider, "ollama")
        translate.assert_called_once_with("We gathered evidence.", model="local:test", focus="evidence")


if __name__ == "__main__":
    unittest.main(verbosity=2)
