import json

import pytest

from unipus_old.core import (
    API,
    SafeError,
    enumerate_answer,
    extract_pages,
    load_session,
    read_progress,
    resolve_url,
    save_progress,
)

TASK_URL = (
    "https://ucontent.unipus.cn/_pc_default/pc.html?cid=test-class#"
    "/course-v1:Example+sample+term/courseware/u1/u1g1/u1g2/u1g3/p_1"
)


class Reply:
    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code

    def json(self):
        return self.body


class FakeCookies:
    def __init__(self):
        self.items = []

    def set(self, *args, **kwargs):
        self.items.append((args, kwargs))


class MockHTTP:
    def __init__(self):
        self.headers = {}
        self.cookies = FakeCookies()
        self.trust_env = True
        self.calls = []
        self.responses = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


def test_load_session_and_resolve_real_url(tmp_path):
    p = tmp_path / "session.json"
    p.write_text(json.dumps({"cookies": [{"name": "jwt", "value": "cookie-value"}], "origins": []}))
    assert load_session(p)["cookies"][0]["name"] == "jwt"

    course, chapter = resolve_url(TASK_URL)
    assert course == "/course-v1:Example+sample+term"
    assert chapter == "/u1g3/"
    assert resolve_url("https://u.unipus.cn/#abc/courseware/x/u123g456/") == ("abc", "/u123g456/")

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"cookies": [{"name": "not-jwt", "value": "x"}]}))
    with pytest.raises(SafeError):
        load_session(bad)


def test_gettoken_then_real_summary_shape():
    h = MockHTTP()
    h.responses = [
        Reply({"openId": "open-id", "token": "annotation-token"}),
        Reply(
            {
                "summary": {
                    "indexMap": {
                        "p_2": {"offset": 5, "qid": "Q2", "rules": ["in", "in"]},
                        "p_1": {"offset": 0, "qid": "Q1", "rules": ["eq"]},
                    },
                    "questionsList": [],
                }
            }
        ),
    ]
    api = API([{"name": "jwt", "value": "cookie"}], session=h)
    pages = api.summary("/course-x", "/u2g25/")
    assert h.trust_env is False
    assert api.token == "annotation-token" and api.open_id == "open-id"
    assert h.calls[0][0:2] == ("GET", "https://u.unipus.cn/user/data/getToken")
    assert h.calls[1][0:2] == (
        "GET",
        "https://ucontent.unipus.cn/course/api/pc/summary/course-x/u2g25/default/",
    )
    assert h.calls[1][2]["headers"]["X-Annotator-Auth-Token"] == "annotation-token"
    assert [p["qid"] for p in pages] == ["Q1", "Q2"]
    assert [p["total"] for p in pages] == [1, 2]


def test_extract_pages_uses_rules_length_from_real_api_sample():
    # 来自实际 /pc/summary 响应的结构（qid 为真实返回，rules 长度即 10 道小题）。
    summary = {
        "indexMap": {
            "p_1": {
                "offset": 0,
                "qid": "62e8d52efd6fd1e485a70cb0",
                "rules": ["eq"] * 10,
            }
        },
        "questionsList": [{"score": 1} for _ in range(10)],
    }
    pages = extract_pages(summary)
    assert len(pages) == 1
    assert pages[0]["total"] == 10
    assert pages[0]["qid"] == "62e8d52efd6fd1e485a70cb0"
    assert len(pages[0]["weights"]) == 10


def test_extract_pages_keeps_question_weights_when_present():
    summary = {
        "indexMap": {"p_1": {"offset": 0, "qid": "Q1", "rules": ["eq", "eq"]}},
        "questionsList": [
            {"path": [["u1", "p_1", 0], ["u1"]], "score": 3},
            {"path": [["u1", "p_1", 1], ["u1"]], "score": 1},
        ],
    }
    assert extract_pages(summary)[0]["weights"] == [3.0, 1.0]


def test_submit_payload_matches_reference():
    h = MockHTTP()
    h.responses = [
        Reply({"data": {"user_answers": {"0": {"isRight": False, "student_answer": "A"}}}})
    ]
    api = API([], session=h)
    api.token = "T"
    result = api.submit("/course-x", "/u1g2/", "Q1", ["B"])
    assert result["0"]["student_answer"] == "A"
    method, url, kw = h.calls[0]
    assert method == "POST"
    assert url == "https://ucontent.unipus.cn/course/api/v3/submit/course-x/u1g2/"
    assert kw["headers"]["X-Annotator-Auth-Token"] == "T"
    assert kw["json"] == {
        "answers": {
            "0": {
                "user_answer": {
                    "qid": "Q1",
                    "answer": {"index": 0, "answer": "B"},
                }
            }
        }
    }


def test_enumerate_answer_advances_only_wrong_items_and_is_bounded():
    seen = []

    def submit(qid, total, choices):
        seen.append(list(choices))
        assert qid == "Q1" and total == 2
        if len(seen) == 1:
            return {
                "0": {"isRight": False, "student_answer": "A"},
                "1": {"isRight": True, "student_answer": "A"},
            }
        return {
            "0": {"isRight": True, "student_answer": "B"},
            "1": {"isRight": True, "student_answer": "A"},
        }

    assert (
        enumerate_answer(submit, "Q1", 2, max_attempts=4, delay=0, sleep=lambda _: None)
        == ["B", "A"]
    )
    assert seen == [["A", "A"], ["B", "A"]]

    calls = []

    def never_right(qid, total, choices):
        calls.append(choices[:])
        return {"0": {"isRight": False, "student_answer": choices[0]}}

    assert enumerate_answer(never_right, "Q", 1, max_attempts=3, delay=0, sleep=lambda _: None) is None
    assert len(calls) == 3


def test_enumerate_answer_rejects_non_choice_response():
    with pytest.raises(SafeError, match="不支持的题型"):
        enumerate_answer(
            lambda q, n, c: {"0": {"isRight": False, "student_answer": "a written answer"}},
            "Q",
            1,
            max_attempts=2,
            delay=0,
            sleep=lambda _: None,
        )


def test_pass_score_stops_when_weighted_score_reaches_target():
    seen = []
    correct = {"0": "B", "1": "C"}

    def submit(qid, total, choices):
        seen.append(list(choices))
        return {
            str(i): {"isRight": choices[i] == correct[str(i)], "student_answer": choices[i]}
            for i in range(total)
        }

    # 题 0 权重 3，题 1 权重 1；第二轮只对题 0 就能得 75 分。
    result = enumerate_answer(
        submit,
        "Q",
        2,
        max_attempts=4,
        delay=0,
        sleep=lambda _: None,
        pass_score=75,
        weights=[3, 1],
    )
    assert result == ["B", "B"] and len(seen) == 2

    # 不设合格线时仍要求全部正确，直到 B、C。
    seen.clear()
    full = enumerate_answer(
        submit, "Q", 2, max_attempts=4, delay=0, sleep=lambda _: None, weights=[3, 1]
    )
    assert full == ["B", "C"] and len(seen) == 3


def test_progress_roundtrip(tmp_path):
    p = tmp_path / "state" / "progress.json"
    save_progress(p, {"done": {"q": ["B"]}})
    assert read_progress(p) == {"done": {"q": ["B"]}}


def test_cli_dry_run_no_post_then_yes_submits_and_resume_skips(monkeypatch, tmp_path):
    import unipus_old.cli as cli

    class FakeAPI:
        posts = 0

        def __init__(self, *a, **k):
            pass

        def summary(self, *a):
            return [
                {
                    "page": "p_1",
                    "qid": "Q1",
                    "offset": 0,
                    "total": 1,
                    "rules": ["eq"],
                }
            ]

        def submit(self, *a):
            FakeAPI.posts += 1
            return {"0": {"isRight": True, "student_answer": "A"}}

    monkeypatch.setattr(cli, "_api_from_state", lambda p: FakeAPI())
    progress = tmp_path / "p.json"
    argv = ["run", "--url", TASK_URL, "--progress", str(progress)]

    assert cli.main(argv) == 0 and FakeAPI.posts == 0
    assert not progress.exists()

    assert cli.main(argv + ["--yes", "--delay", "0"]) == 0
    assert FakeAPI.posts == 1
    assert read_progress(progress)["done"]["Q1"] == ["A"]

    # 再次运行会从断点跳过，不重复 POST。
    assert cli.main(argv + ["--yes", "--delay", "0"]) == 0
    assert FakeAPI.posts == 1

    # resume 使用进度中保存的 pages，不需要 --url，也不会重复已完成的 qid。
    assert cli.main(["resume", "--progress", str(progress), "--yes"]) == 0
    assert FakeAPI.posts == 1


def test_cli_pass_score_stops_cli_enumeration_early(monkeypatch, tmp_path):
    import unipus_old.cli as cli

    class WeightedFakeAPI:
        posts = 0

        def __init__(self, *a, **k):
            pass

        def summary(self, *a):
            return [
                {
                    "page": "p_1",
                    "qid": "Q1",
                    "offset": 0,
                    "total": 2,
                    "rules": ["eq", "eq"],
                    "weights": [3.0, 1.0],
                }
            ]

        def submit(self, course, chapter, qid, choices):
            WeightedFakeAPI.posts += 1
            correct = {"0": "B", "1": "C"}
            return {
                str(i): {"isRight": choices[i] == correct[str(i)], "student_answer": choices[i]}
                for i in range(len(choices))
            }

    monkeypatch.setattr(cli, "_api_from_state", lambda p: WeightedFakeAPI())
    progress = tmp_path / "weighted-progress.json"
    rc = cli.main(
        [
            "run",
            "--url",
            TASK_URL,
            "--progress",
            str(progress),
            "--yes",
            "--pass-score",
            "75",
            "--max-attempts",
            "4",
            "--delay",
            "0",
        ]
    )
    assert rc == 0 and WeightedFakeAPI.posts == 2
    assert read_progress(progress)["done"]["Q1"] == ["B", "B"]
