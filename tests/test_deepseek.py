import json
from types import SimpleNamespace

import pytest

from unipus_old.core import SafeError
from unipus_old.deepseek import (
    CachedDeepSeekClient,
    DeepSeekClient,
    build_choice_batch_messages,
    build_choice_messages,
    build_text_messages,
    load_deepseek_config,
    parse_choice_answers,
    parse_choice_batch_answers,
    parse_text_answers,
)


OPTIONS = [
    {"letter": "A", "text": "first option"},
    {"letter": "B", "text": "second option"},
    {"letter": "C", "text": "third option"},
]


def test_load_config_and_build_messages(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"base_url": "https://api.deepseek.com", "api_key": "k", "model": "deepseek-chat"}))
    loaded = load_deepseek_config(cfg)
    assert loaded["model"] == "deepseek-chat"
    messages = build_choice_messages("Choose the advice(s).", OPTIONS)
    assert messages[0]["role"] == "system"
    assert "Choose the advice(s)." in messages[1]["content"]
    assert "A. first option" in messages[1]["content"]
    assert "answers" in messages[1]["content"]


def test_config_rejects_non_object_and_insecure_url(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text("[]", encoding="utf-8")
    with pytest.raises(SafeError, match="JSON 对象"):
        load_deepseek_config(cfg)
    cfg.write_text(json.dumps({"base_url": "http://example.test", "api_key": "k", "model": "m"}), encoding="utf-8")
    with pytest.raises(SafeError, match="HTTPS"):
        load_deepseek_config(cfg)


def test_parse_choice_answers_json_plain_and_invalid():
    assert parse_choice_answers('{"answers":["C","A"]}', ["A", "B", "C"]) == ["A", "C"]
    assert parse_choice_answers('```json\n{"answers":["A"]}\n```', ["A", "B"]) == ["A"]
    assert parse_choice_answers("A, C", ["A", "B", "C"]) == ["A", "C"]
    assert parse_choice_answers('["B"]', ["A", "B"]) == ["B"]
    with pytest.raises(SafeError):
        parse_choice_answers('{"answers":["Z"]}', ["A", "B"])
    with pytest.raises(SafeError):
        parse_choice_answers("I think the answer is unclear", ["A", "B"])


def test_text_messages_and_answer_array_validation():
    messages = build_text_messages("1. I need to ___ my plan.\n2. She gave me ___ advice.", 2)
    assert "2 个输入框" in messages[1]["content"]
    assert '{"answers":["answer 1","answer 2"]}' in messages[1]["content"]
    assert parse_text_answers('{"answers":["give","useful"]}', 2) == ["give", "useful"]
    assert parse_text_answers('```json\n{"answers":["a","b"]}\n```', 2) == ["a", "b"]
    with pytest.raises(SafeError):
        parse_text_answers('{"answers":["only one"]}', 2)
    with pytest.raises(SafeError):
        parse_text_answers('{"answers":["ok",""]}', 2)
    with pytest.raises(SafeError):
        parse_text_answers("not json", 2)


def test_batch_choice_messages_and_parser():
    groups = [
        {"question": "Q1", "options": [{"letter": "A", "text": "a"}, {"letter": "B", "text": "b"}]},
        {"question": "Q2", "options": [{"letter": "A", "text": "a"}, {"letter": "C", "text": "c"}]},
    ]
    messages = build_choice_batch_messages("Choose best.", "read passage", groups)
    user = messages[1]["content"]
    assert "【第1题】" in user and "【第2题】" in user and "read passage" in user
    assert parse_choice_batch_answers('{"answers":["B","AC"]}', groups) == [["B"], ["A", "C"]]
    assert parse_choice_batch_answers('{"answers":[["B"],["C","A"]]}', groups) == [["B"], ["A", "C"]]
    with pytest.raises(SafeError):
        parse_choice_batch_answers('{"answers":["B"]}', groups)
    with pytest.raises(SafeError):
        parse_choice_batch_answers('{"answers":["B","D"]}', groups)


def test_cached_deepseek_client_reuses_answers(tmp_path):
    fake = FakePostSession('{"answers":["A","C"]}')
    inner = DeepSeekClient(
        {"base_url": "https://api.deepseek.com", "api_key": "test-key", "model": "deepseek-chat"},
        session=fake,
    )
    cache = tmp_path / "cache.json"
    client = CachedDeepSeekClient(inner, cache)
    assert client.answer_choice("Choose.", OPTIONS) == ["A", "C"]
    assert client.answer_choice("Choose.", OPTIONS) == ["A", "C"]
    assert len(fake.calls) == 1
    assert client.hits == 1 and client.misses == 1
    second = CachedDeepSeekClient(inner, cache)
    assert second.answer_choice("Choose.", OPTIONS) == ["A", "C"]
    assert len(fake.calls) == 1


class DeepSeekResponse:
    status_code = 200
    text = ""

    def __init__(self, content):
        self._content = content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


class FakePostSession:
    def __init__(self, content):
        self.calls = []
        self.content = content

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return DeepSeekResponse(self.content)


def test_deepseek_client_uses_openai_compatible_chat_completions():
    fake = FakePostSession('{"answers":["A","C"]}')
    client = DeepSeekClient(
        {"base_url": "https://api.deepseek.com", "api_key": "test-key", "model": "deepseek-chat", "max_tokens": 2048},
        session=fake,
    )
    assert client.answer_choice("Choose the advice(s).", OPTIONS) == ["A", "C"]
    call = fake.calls[0]
    assert call["url"] == "https://api.deepseek.com/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "deepseek-chat"
    assert call["json"]["temperature"] == 0.0
    assert call["json"]["response_format"] == {"type": "json_object"}
    assert call["json"]["messages"][0]["role"] == "system"


def test_http_error_body_is_not_echoed():
    class ErrorResponse(DeepSeekResponse):
        status_code = 400
        text = "private-token-value"

    class ErrorSession(FakePostSession):
        def post(self, url, headers=None, json=None, timeout=None):
            return ErrorResponse("rejected")

    client = DeepSeekClient(
        {"base_url": "https://api.deepseek.com", "api_key": "test-key", "model": "deepseek-chat"},
        session=ErrorSession("ignored"),
    )
    with pytest.raises(SafeError) as exc_info:
        client.answer_choice("Choose", OPTIONS)
    assert "private-token-value" not in str(exc_info.value)


def test_deepseek_client_answer_text():
    fake = FakePostSession('{"answers":["give advice","career plan"]}')
    client = DeepSeekClient(
        {"base_url": "https://api.deepseek.com", "api_key": "test-key", "model": "deepseek-chat"},
        session=fake,
    )
    assert client.answer_text("1. ___ advice. 2. ___ plan.", 2) == ["give advice", "career plan"]
    payload = fake.calls[0]["json"]
    assert payload["response_format"] == {"type": "json_object"}
    assert "2 个输入框" in payload["messages"][1]["content"]


def test_task_page_url_reconstructed_from_catalog(tmp_path):
    import unipus_old.cli as cli

    catalog = {
        "catalog_url": "https://u.unipus.cn/user/student/mycourse/courseCatalog?courseId=test-course&school_id=test-school&eccId=test-enrollment&classId=test-class&coursetype=0",
        "course_id": "/course-v1:Example+sample+term",
        "tasks": [
            {
                "id": "u1g3",
                "url": "u1g3",
                "url_path": ["u1", "u1g1", "u1g2", "u1g3"],
                "base": "v3choice",
                "path": ["x"],
            },
            {
                "id": "u1g4",
                "url": "u1g4",
                "url_path": ["u1", "u1g1", "u1g2", "u1g4"],
                "base": "v3choice",
                "path": ["y"],
            },
            {
                "id": "u1g5",
                "url": "u1g5",
                "url_path": ["u1", "u1g1", "u1g2", "u1g5"],
                "base": "v3fillBlank",
                "path": ["z"],
            },
        ],
    }
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps(catalog), encoding="utf-8")
    url = cli._task_page_url(SimpleNamespace(url=None, task="u1g3", catalog=str(p)))
    assert url == (
        "https://ucontent.unipus.cn/_pc_default/pc.html?cid=test-class&appid=5&schId=test-school"
        "#/course-v1:Example+sample+term/courseware/u1/u1g1/u1g2/u1g3/p_1"
    )
    url2 = cli._task_page_url(SimpleNamespace(url=None, task="1", catalog=str(p)))
    assert url2 == url

    targets = cli._solve_task_urls(SimpleNamespace(url=None, task=["u1g3", "2"], catalog=str(p)))
    assert [tid for _, tid in targets] == ["u1g3", "u1g4"]
    choice_targets = cli._solve_task_urls(SimpleNamespace(url=None, task=["choice"], catalog=str(p)))
    assert [tid for _, tid in choice_targets] == ["u1g3", "u1g4"]
    text_targets = cli._solve_task_urls(SimpleNamespace(url=None, task=["fillblank"], catalog=str(p)))
    assert [tid for _, tid in text_targets] == ["u1g5"]
