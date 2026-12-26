"""DeepSeek OpenAI 兼容接口（仅用于根据题干生成答案，不参与 U 校园接口）。"""

from __future__ import annotations

import json
import re
import hashlib
from pathlib import Path

import requests

from .core import SafeError


def load_deepseek_config(path):
    p = Path(path)
    if not p.exists():
        raise SafeError("DeepSeek 配置文件不存在")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SafeError("DeepSeek 配置文件无法读取或 JSON 格式错误") from exc
    if not isinstance(cfg, dict):
        raise SafeError("DeepSeek 配置必须是 JSON 对象")
    for key in ("base_url", "api_key", "model"):
        if not str(cfg.get(key) or "").strip():
            raise SafeError(f"DeepSeek 配置缺少 {key}")
    base_url = str(cfg["base_url"]).strip().rstrip("/")
    if not base_url.startswith("https://"):
        raise SafeError("DeepSeek base_url 必须使用 HTTPS")
    cfg["base_url"] = base_url
    return cfg


def build_choice_messages(direction, options):
    """构建选择题（单选/多选）的 DeepSeek 对话消息。"""

    opts = sorted(options, key=lambda x: x["letter"])
    option_text = "\n".join(f"{o['letter']}. {o['text']}" for o in opts)
    allowed = "".join(o["letter"] for o in opts)
    system = (
        "你是严谨的英语课程答题助手。请根据题干和选项进行推理，"
        "仅从给定选项字母中选出正确答案。题干出现 advice(s)、choose、select 等可能为多选；"
        "若为多选，必须给出全部正确选项，不要多选或少选。只输出 JSON，不要解释或 Markdown。"
    )
    user = (
        f"题目/要求：\n{direction}\n\n选项：\n{option_text}\n\n"
        f"可选字母：{allowed}。\n"
        "请只返回 JSON 对象，格式严格为 {\"answers\":[\"A\",\"C\"]}；"
        "单选也返回数组（例如 {\"answers\":[\"B\"]}）。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_text_messages(question_text, field_count):
    """构建填空题/简答题的 DeepSeek 对话消息。"""

    if field_count < 1:
        raise SafeError("页面没有可填写的输入框")
    system = (
        "你是严谨的英语课程答题助手。请先理解整段题目、词库和上下文，再作答。"
        "只输出 JSON，不要解释或 Markdown。答案必须是可直接填入网页输入框的英文文本，"
        "不要带题号或序号。"
    )
    user = (
        f"题目（来自旧版 U 校园页面，可能包含题目要求、词库、若干小题）：\n\n{question_text}\n\n"
        f"页面上按从上到下、从左到右（DOM 顺序）共有 {field_count} 个输入框。"
        f"请给出按输入框顺序排列的答案数组，长度必须正好为 {field_count}。"
        "注意每个空词形、时态、单复数、大小写、搭配要符合句子语法；若遇到词库题，"
        "每个词只能按题目要求使用。\n"
        "只返回 JSON 对象，格式严格为 {\"answers\":[\"answer 1\",\"answer 2\"]}。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_choice_batch_messages(direction, material, groups):
    """一页多道选择题时合并为一次模型调用，减少分次请求的开销。"""

    system = (
        "你是严谨的英语课程答题助手。请仔细阅读题目要求、阅读原文和每道题的选项后作答。"
        "只输出 JSON，不要解释或 Markdown。"
    )
    parts = []
    if direction:
        parts.append("题目要求：\n" + str(direction))
    if material:
        parts.append("阅读材料/上下文：\n" + str(material))
    for i, group in enumerate(groups, 1):
        lines = [f"【第{i}题】{group.get('question') or ''}"]
        for opt in group.get("options") or []:
            lines.append(f"{opt['letter']}. {opt['text']}")
        parts.append("\n".join(lines))
    rules = (
        f"以上共 {len(groups)} 道选择题。单选题每个答案为一个字母；多选题把所选字母连写，例如 \"AC\"。"
        f"请按题号 1 到 {len(groups)} 的顺序返回长度为 {len(groups)} 的字符串数组。"
        '只返回 JSON 对象，格式严格为 {"answers":["C","AC",...]}。'
    )
    parts.append(rules)
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def parse_choice_batch_answers(content, groups):
    """解析批量选择题 JSON；返回与 groups 对齐的字母列表列表。"""

    parsed = _json_payload(content)
    if isinstance(parsed, dict):
        value = None
        for key in ("answers", "answer", "results", "choices"):
            if key in parsed:
                value = parsed[key]
                break
        if value is None and len(parsed) == 1:
            value = next(iter(parsed.values()))
    else:
        value = parsed
    if not isinstance(value, list) or len(value) != len(groups):
        raise SafeError(f"DeepSeek 未返回长度为 {len(groups)} 的批量选择题答案")
    parsed_groups = []
    for i, (item, group) in enumerate(zip(value, groups), 1):
        allowed = {o["letter"].upper() for o in group.get("options") or []}
        if isinstance(item, dict):
            for key in ("answers", "letters", "answer"):
                if key in item:
                    item = item[key]
                    break
        if isinstance(item, str):
            letters = re.findall(r"[A-Za-z]", item.upper())
        elif isinstance(item, list):
            letters = []
            for x in item:
                if not isinstance(x, str):
                    raise SafeError(f"第 {i} 题答案格式无法解析")
                letters.extend(re.findall(r"[A-Za-z]", x.upper()))
        else:
            raise SafeError(f"第 {i} 题答案格式无法解析")
        letters = sorted(set(letters))
        if not letters or any(x not in allowed for x in letters):
            raise SafeError(f"第 {i} 题 DeepSeek 答案不在页面选项内：{letters}")
        parsed_groups.append(letters)
    return parsed_groups


def _json_payload(content):
    raw = str(content or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I).strip()
    raw = re.sub(r"\s*```$", "", raw).strip()
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except (ValueError, TypeError):
                pass
    return None


def parse_text_answers(content, field_count):
    """解析填空题/简答题答案数组，必须恰好覆盖全部输入框。"""

    parsed = _json_payload(content)
    if isinstance(parsed, dict):
        value = None
        for key in ("answers", "answer", "blanks", "values"):
            if key in parsed:
                value = parsed[key]
                break
        if value is None and len(parsed) == 1:
            value = next(iter(parsed.values()))
    else:
        value = parsed
    if isinstance(value, (str, int, float)):
        value = [value]
    if not isinstance(value, list) or len(value) != field_count:
        raise SafeError(f"DeepSeek 未返回长度为 {field_count} 的 answers 数组")
    answers = []
    for item in value:
        if isinstance(item, bool) or item is None:
            raise SafeError("DeepSeek 返回了无效的填空答案")
        text = str(item).strip()
        if not text:
            raise SafeError("DeepSeek 返回了空的填空答案")
        answers.append(text)
    return answers


def parse_choice_answers(content, allowed_letters):
    """解析模型答案并校验全部字母都在页面选项里。"""

    allowed = set(str(x).upper() for x in allowed_letters)
    if not allowed:
        raise SafeError("当前页面没有可用的选项字母")
    raw = str(content or "").strip()
    # 容错：去掉 Markdown 代码围栏。
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I).strip()
    raw = re.sub(r"\s*```$", "", raw).strip()

    def collect(value):
        if isinstance(value, str):
            return re.findall(r"[A-Za-z]", value.upper())
        if isinstance(value, (list, tuple, set)):
            out = []
            for item in value:
                out.extend(collect(item))
            return out
        return []

    letters = []
    parsed = None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except (ValueError, TypeError):
                parsed = None
    if isinstance(parsed, dict):
        for key in ("answers", "answer", "letters", "choices"):
            if key in parsed:
                letters = collect(parsed[key])
                break
    elif isinstance(parsed, (list, str)):
        letters = collect(parsed)
    if not letters:
        # 容错：模型没有用 JSON，但整段只是 A,C / AC 这种答案格式。
        m = re.fullmatch(r"[A-Za-z](?:\s*[,，、/;；\s]\s*[A-Za-z])*\s*", raw)
        if m:
            letters = re.findall(r"[A-Za-z]", raw.upper())
    letters = list(dict.fromkeys(letters))
    if not letters:
        raise SafeError("DeepSeek 返回无法解析为选项字母；原始内容：" + raw[:160])
    invalid = [x for x in letters if x not in allowed]
    if invalid:
        raise SafeError(f"DeepSeek 返回了页面不存在的选项：{','.join(invalid)}")
    return sorted(letters)


class DeepSeekClient:
    """使用 OpenAI 兼容 /chat/completions 调用 DeepSeek。"""

    def __init__(self, config, session=None, timeout=None):
        self.config = dict(config)
        self.base_url = str(config["base_url"]).rstrip("/")
        self.api_key = str(config["api_key"])
        self.model = str(config["model"])
        # DeepSeek 需要走系统/环境代理（系统代理由请求库自带的 trust_env 处理），
        # 与 U 校园的直连 API 客户端分开。
        self.session = session or requests.Session()
        self.timeout = float(timeout or config.get("timeout") or 120)

    def _post(self, payload):
        url = self.base_url + "/chat/completions"
        headers = {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"}
        try:
            response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise SafeError(f"无法连接 DeepSeek 接口：{type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise SafeError(f"DeepSeek API Key 无效/未授权（HTTP {response.status_code}），请检查 config.json")
        if response.status_code >= 400:
            # 服务端正文可能含请求片段或其他敏感信息，因此不输出。
            raise SafeError(f"DeepSeek 返回 HTTP {response.status_code}")
        try:
            data = response.json()
            content = data["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise SafeError("DeepSeek 响应格式无效") from exc
        if not str(content).strip():
            raise SafeError("DeepSeek 返回空内容")
        return str(content)

    def answer_choice(self, direction, options):
        messages = build_choice_messages(direction, options)
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": int(self.config.get("max_tokens") or 4096),
            "response_format": {"type": "json_object"},
        }
        content = self._post(payload)
        allowed = [o["letter"] for o in options]
        return parse_choice_answers(content, allowed)

    def answer_text(self, question_text, field_count):
        messages = build_text_messages(question_text, field_count)
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": int(self.config.get("max_tokens") or 4096),
            "response_format": {"type": "json_object"},
        }
        content = self._post(payload)
        return parse_text_answers(content, field_count)

    def answer_choice_batch(self, direction, material, groups):
        messages = build_choice_batch_messages(direction, material, groups)
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": int(self.config.get("max_tokens") or 4096),
            "response_format": {"type": "json_object"},
        }
        content = self._post(payload)
        return parse_choice_batch_answers(content, groups)

    def test_connection(self):
        content = self._post(
            {
                "model": self.model,
                "messages": [{"role": "user", "content": "只回复 OK"}],
                "temperature": 0.0,
                "max_tokens": 16,
            }
        )
        return str(content).strip()


class CachedDeepSeekClient:
    """按「题目 + 选项」指纹缓存 DeepSeek 答案，避免 dry-run 后提交重复消耗额度。"""

    def __init__(self, inner, cache_path, enabled=True):
        self.inner = inner
        self.config = getattr(inner, "config", {}) or {}
        self.cache_path = Path(cache_path)
        self.enabled = bool(enabled)
        self.cache = {}
        self.hits = 0
        self.misses = 0
        if self.enabled:
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.cache = data
            except (OSError, ValueError):
                self.cache = {}

    @staticmethod
    def _key(kind, payload):
        raw = json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _get(self, key):
        return self.cache.get(key) if self.enabled else None

    def _put(self, key, value):
        if not self.enabled:
            return
        self.cache[key] = value
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.cache_path)
        except OSError:
            pass

    def answer_choice_batch(self, direction, material, groups):
        payload = {
            "direction": direction,
            "material": material,
            "groups": [
                {"question": g.get("question"), "options": [
                    {"letter": o.get("letter"), "text": o.get("text")} for o in g.get("options") or []
                ]}
                for g in groups
            ],
        }
        key = self._key("choice_batch", payload)
        cached = self._get(key)
        if isinstance(cached, list) and len(cached) == len(groups):
            self.hits += 1
            return json.loads(json.dumps(cached))
        self.misses += 1
        result = self.inner.answer_choice_batch(direction, material, groups)
        self._put(key, result)
        return result

    def answer_choice(self, direction, options):
        key = self._key("choice", {"direction": direction, "options": [
            {"letter": o.get("letter"), "text": o.get("text")} for o in options
        ]})
        cached = self._get(key)
        if isinstance(cached, list) and cached:
            self.hits += 1
            return list(cached)
        self.misses += 1
        result = self.inner.answer_choice(direction, options)
        self._put(key, result)
        return result

    def answer_text(self, question_text, field_count):
        key = self._key("text", {"text": question_text, "count": field_count})
        cached = self._get(key)
        if isinstance(cached, list) and len(cached) == field_count:
            self.hits += 1
            return list(cached)
        self.misses += 1
        result = self.inner.answer_text(question_text, field_count)
        self._put(key, result)
        return result

    def test_connection(self):
        return self.inner.test_connection()
