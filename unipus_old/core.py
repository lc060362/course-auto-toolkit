"""旧版 U 校园（u.unipus.cn / ucontent.unipus.cn）的 HTTP API 客户端。

该模块不调用任何大模型。它只使用旧版网页自身使用的 HTTP 接口：
* 登录后的 cookies 用来向 u.unipus.cn/user/data/getToken 换取标注令牌；
* ucontent.unipus.cn 的 summary 接口返回每页 qid 与题目数；
* submit 接口按页提交答案，并返回每题 isRight/student_answer。

U 校园请求必须直连。requests.Session 固定 trust_env=False，浏览器登录则会
关闭代理（由 CLI 启动参数负责），以避免代理出口触发站点 403。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests


class SafeError(RuntimeError):
    """可展示给用户的、不含敏感信息的错误。"""


# 旧版网页里实际使用的接口根地址。
U_ORIGIN = "https://u.unipus.cn"
CONTENT_ORIGIN = "https://ucontent.unipus.cn"
TOKEN_URL = f"{U_ORIGIN}/user/data/getToken"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36 Edg/121.0.0.0"
)


def load_session(path):
    """读取 Playwright storage_state 文件并验证 cookies 存在。"""

    p = Path(path)
    if not p.exists():
        raise SafeError("登录态文件不存在；请先运行 login")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SafeError("登录态文件无法读取或 JSON 格式无效") from exc
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list) or not cookies:
        raise SafeError("登录态文件没有 cookies；请重新运行 login")
    names = {str(c.get("name")) for c in cookies if isinstance(c, dict)}
    if "jwt" not in names:
        raise SafeError("登录态缺少 jwt cookie；请重新运行 login")
    return data


def resolve_url(url):
    """从旧版播放器任务页 URL 解析 course 与 chapter。

    真实示例（# 后以 / 开头，chapter 为最后一个 /u数字g数字/）：
    https://ucontent.unipus.cn/_pc_default/pc.html?cid=...#/course-v1:Example+course+term/courseware/unit/unit-task/p_1

    返回的 course 保留开头的斜杠，因为接口路径是 /course/api/pc/summary + course + chapter + default/。
    """

    if not isinstance(url, str) or "courseware" not in url or "#" not in url:
        raise SafeError("任务 URL 应包含 #.../courseware/.../u数字g数字/...")
    courses = re.findall(r"(?<=#).+?(?=/courseware)", url)
    chapters = re.findall(r"/u[0-9]+g[0-9]+/", url)
    if not courses or not chapters:
        raise SafeError("任务 URL 不符合旧版 courseware/u数字g数字 格式")
    # 真实 URL 的 # 后面紧跟 /course-v1:...；若调用方只有一个自定义短名则原样返回。
    return courses[-1], chapters[-1]


def extract_pages(summary):
    """把 pc/summary 的 summary 对象规范化为页面列表（保留服务端顺序）。

    每项：{"page": p_1, "qid": ..., "offset": 0, "total": 10, "rules": [...]}。
    rules 的长度来自真实接口（indexMap[p].rules），就是该页的小题数。
    """

    if not isinstance(summary, dict):
        raise SafeError("summary 响应格式无效")
    index_map = summary.get("indexMap") or {}
    if not isinstance(index_map, dict):
        raise SafeError("summary.indexMap 格式无效")
    # questionsList 里每项的 path[0] 形如 [任务id, 页key, 小题序号]，score 是该小题分值。
    # 用于按真实权重计算合格分；若该字段缺失，则退化为每题等权 1 分。
    score_map = {}
    for item in (summary.get("questionsList") or []):
        try:
            page_key = str(item["path"][0][1])
            index = int(item["path"][0][2])
            score = float(item.get("score", 1) or 1)
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        score_map.setdefault(page_key, {})[index] = score
    pages = []
    for key, node in index_map.items():
        if not isinstance(node, dict):
            continue
        qid = node.get("qid")
        rules = node.get("rules") if isinstance(node.get("rules"), list) else []
        if not qid:
            continue
        key_str = str(key)
        weights_by_index = score_map.get(key_str, {})
        if len(weights_by_index) == len(rules) and len(rules) > 0:
            weights = [float(weights_by_index.get(i, 1)) for i in range(len(rules))]
        else:
            weights = [1.0] * len(rules)
        pages.append(
            {
                "page": key_str,
                "qid": str(qid),
                "offset": node.get("offset"),
                "total": len(rules),
                "rules": list(rules),
                "weights": weights,
            }
        )
    pages.sort(key=lambda x: (x["offset"] is None, x["offset"] if isinstance(x["offset"], (int, float)) else 0))
    return pages


def flatten_course(course):
    """递归展平课程树，返回有 url 的叶子任务。"""

    tasks = []

    def walk(node, trail, url_trail):
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "").strip()
        path = trail + ([name] if name else [])
        node_url = str(node.get("url") or "").strip().strip("/")
        node_url_trail = url_trail + ([node_url] if node_url else [])
        children = node.get("children") or []
        if children:
            for child in children:
                walk(child, path, node_url_trail)
            return
        url = node.get("url")
        if not url:
            return
        # 旧版课程树里真正的练习是 role=group 且带 base（题型）或 tab_type 的叶子。
        tasks.append(
            {
                "id": str(url),
                "path": [p for i, p in enumerate(path) if i == 0 or p != path[i - 1]],
                "name": name,
                "role": node.get("role"),
                "base": node.get("base"),
                "tab_type": node.get("tab_type"),
                "question_num": node.get("question_num"),
                "url": str(url),
                "url_path": node_url_trail,
            }
        )

    for unit in (course or {}).get("units", []):
        walk(unit, [], [])
    return tasks


def extract_course_id(html):
    m = re.search(r"var\s+courseId\s*=\s*['\"]([^'\"]+)['\"]", html or "")
    if not m:
        raise SafeError("课程目录页未找到 courseId；登录态可能无效")
    value = m.group(1).strip()
    return value if value.startswith("/") else "/" + value


class API:
    """已登录的旧版 U 校园 API 客户端。

    cookies 是 Playwright storage_state 的 cookies 列表。构造后第一次调用
    API 时会自动向 /user/data/getToken 获取 x-annotator-auth-token。
    """

    def __init__(self, cookies, session=None, timeout=20):
        self.http = session or requests.Session()
        # 关键：忽略 HTTP(S)_PROXY 及系统代理，U 校园走直连。
        self.http.trust_env = False
        self.http.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "User-Agent": USER_AGENT,
                "Referer": U_ORIGIN + "/",
            }
        )
        for c in cookies or []:
            if not isinstance(c, dict):
                continue
            if c.get("name") and c.get("value") is not None:
                try:
                    self.http.cookies.set(
                        str(c["name"]),
                        str(c["value"]),
                        domain=c.get("domain"),
                        path=c.get("path") or "/",
                    )
                except Exception:
                    # 单个格式异常的 cookie 不应让整个客户端崩溃。
                    continue
        self.timeout = timeout
        self.token = None
        self.open_id = None

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except ValueError as exc:
            raise SafeError("API 未返回有效 JSON；可能需要重新登录") from exc

    @staticmethod
    def _risk_check(body):
        if not isinstance(body, dict):
            return
        msg = str(body.get("msg") or body.get("message") or "").lower()
        if any(k in msg for k in ("安全验证", "风控", "risk control", "captcha", "异常行为")):
            raise SafeError("检测到安全验证/风控，请停止并由人工处理")
        # 仅对已知的旧接口业务码做提醒；不把接口里的正常题干预报当成风控。
        if body.get("code") not in (None, 0, "0"):
            raise SafeError("旧版 API 返回业务错误（code=%s）" % body.get("code"))

    def _raw(self, method, url, *, headers=None, payload=None):
        try:
            return self.http.request(method, url, headers=headers, json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise SafeError(f"请求失败：{type(exc).__name__}") from exc

    @staticmethod
    def _status_error(response):
        if response.status_code in (401, 403):
            raise SafeError(f"登录失效或权限不足（HTTP {response.status_code}）；请重新运行 login")
        if response.status_code >= 400:
            raise SafeError(f"旧版 API 返回 HTTP {response.status_code}")

    def refresh_token(self):
        """向旧版网页的 getToken 接口换取 x-annotator-auth-token。"""

        response = self._raw("GET", TOKEN_URL)
        self._status_error(response)
        body = self._json(response)
        if isinstance(body, dict) and isinstance(body.get("data"), dict):
            body = body["data"]
        token = body.get("token") if isinstance(body, dict) else None
        open_id = body.get("openId") if isinstance(body, dict) else None
        if not token:
            raise SafeError("getToken 未返回 token；登录态可能已失效，请重新 login")
        self.token = str(token)
        self.open_id = str(open_id) if open_id else self.open_id
        return self.token

    def _content_request(self, method, url, payload=None):
        """带标注令牌的 ucontent API 请求；401 时自动刷新令牌重试一次。"""

        for attempt in range(2):
            if not self.token:
                self.refresh_token()
            headers = {"X-Annotator-Auth-Token": self.token}
            response = self._raw(method, url, headers=headers, payload=payload)
            if response.status_code in (401, 403) and attempt == 0:
                self.refresh_token()
                continue
            self._status_error(response)
            body = self._json(response)
            self._risk_check(body)
            return body
        raise SafeError("旧版 API 鉴权失败；请重新运行 login")

    def get_text(self, url):
        """读取旧版网页 HTML（只读；用于从目录页解析真实 courseId）。"""

        response = self._raw("GET", url)
        self._status_error(response)
        return response.text

    def summary(self, course, chapter):
        url = f"{CONTENT_ORIGIN}/course/api/pc/summary{course}{chapter}default/"
        body = self._content_request("GET", url)
        summary = body.get("summary") if isinstance(body, dict) else None
        return extract_pages(summary)

    def submit(self, course, chapter, qid, choices):
        """提交一页的作答，返回 data.user_answers 映射。

        路径与 payload 结构来自旧版网页客户端/公开参考实现。choices 是
        ["A", "B", ...]，长度等于该页小题数（summary 的 rules 长度）。
        """

        payload = {
            "answers": {
                str(i): {
                    "user_answer": {
                        "qid": qid,
                        "answer": {"index": i, "answer": choice},
                    }
                }
                for i, choice in enumerate(choices)
            }
        }
        url = f"{CONTENT_ORIGIN}/course/api/v3/submit{course}{chapter}"
        body = self._content_request("POST", url, payload)
        data = body.get("data") if isinstance(body, dict) else None
        answers = data.get("user_answers") if isinstance(data, dict) else None
        if not isinstance(answers, dict):
            raise SafeError("submit 响应缺少 data.user_answers")
        return answers

    def course(self, course_id):
        """读取课程树（courseId 可带或不带开头的 /）。"""

        cid = str(course_id)
        if not cid.startswith("/"):
            cid = "/" + cid
        url = f"{CONTENT_ORIGIN}/course/api/course{cid}/default/"
        body = self._content_request("GET", url)
        raw = body.get("course") if isinstance(body, dict) else None
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except json.JSONDecodeError as exc:
                raise SafeError("课程树 course 字段不是有效 JSON") from exc
        if isinstance(raw, dict):
            return raw
        raise SafeError("课程树响应缺少 course")

    def course_catalog(self, catalog_url):
        """从旧版 courseCatalog 页面解析 courseId，并返回 (course_id, course_tree)。"""

        html = self.get_text(catalog_url)
        course_id = extract_course_id(html)
        return course_id, self.course(course_id)

    def progress(self, course_id):
        """读取课程总进度（只读；没有 openId 时先刷新令牌）。"""

        if not self.open_id:
            self.refresh_token()
        cid = str(course_id)
        if not cid.startswith("/"):
            cid = "/" + cid
        url = f"{CONTENT_ORIGIN}/course/api/v2/course_progress{cid}/{self.open_id}/default/"
        return self._content_request("GET", url)


def initial_choices(total, choice="A"):
    if total <= 0:
        raise SafeError("题目数必须大于 0（summary 未提供 rules）")
    return [choice] * total


def enumerate_answer(
    submit,
    qid,
    total,
    max_attempts=8,
    delay=0.5,
    sleep=time.sleep,
    initial=None,
    on_attempt=None,
    pass_score=None,
    weights=None,
):
    """有界枚举一页的答案。

    submit(qid, total, choices) 返回 data.user_answers 映射。每轮只把
    isRight=false 的小题沿 A→G 前进一格。pass_score 为 None 时要求全部正确
    （100 分）才返回；否则按 weights（来自 summary.questionsList 的分值，
    缺省等权）计算百分制分数，达到 pass_score 即返回答案列表。
    达到 max_attempts 仍未全对时返回 None，绝不无限重试。
    """

    if total <= 0:
        raise SafeError("题目数必须大于 0")
    if max_attempts < 1:
        raise ValueError("max_attempts 必须大于零")
    if pass_score is not None and not 0 <= float(pass_score) <= 100:
        raise ValueError("pass_score 必须在 0-100 之间")
    codes = "ABCDEFG"
    weights = list(weights) if weights is not None else [1.0] * total
    if len(weights) != total or any(float(w) <= 0 for w in weights):
        raise SafeError("题目分值与 total 不一致")
    weight_total = sum(float(w) for w in weights)
    choices = list(initial) if initial is not None else initial_choices(total)
    if len(choices) != total:
        raise SafeError("恢复答案长度与 total 不一致")
    for i, choice in enumerate(choices):
        if not (isinstance(choice, str) and len(choice) == 1 and choice.upper() in codes):
            raise SafeError(f"起始答案第 {i + 1} 项不是 A-G 中的单字母")
        choices[i] = choice.upper()

    for attempt in range(max_attempts):
        result = submit(qid, total, choices)
        if not isinstance(result, dict):
            raise SafeError("submit 响应格式无效")
        normalized = []
        for i in range(total):
            item = result.get(str(i))
            if not isinstance(item, dict) or "isRight" not in item:
                raise SafeError(f"submit 响应缺少第 {i + 1} 题的 isRight")
            raw_choice = item.get("student_answer")
            if isinstance(raw_choice, str):
                raw_choice = raw_choice.strip().upper()
            if not (isinstance(raw_choice, str) and len(raw_choice) == 1 and raw_choice in codes):
                raise SafeError(
                    f"第 {i + 1} 题 student_answer 不是 A-G 单字母（可能是不支持的题型），停止枚举"
                )
            normalized.append({"choice": raw_choice, "isRight": item.get("isRight") is True})
        if on_attempt is not None:
            on_attempt(attempt + 1, list(choices), normalized)
        earned = sum(
            float(weight) for weight, item in zip(weights, normalized) if item["isRight"]
        )
        percent = earned * 100.0 / weight_total
        if pass_score is None and all(x["isRight"] for x in normalized):
            return [x["choice"] for x in normalized]
        if pass_score is not None and percent + 1e-9 >= float(pass_score):
            return [x["choice"] for x in normalized]
        changed = False
        for i, item in enumerate(normalized):
            if not item["isRight"]:
                idx = codes.find(item["choice"]) + 1
                if idx < len(codes):
                    next_choice = codes[idx]
                    if choices[i] != next_choice:
                        choices[i] = next_choice
                        changed = True
        if not changed:
            break
        if attempt + 1 < max_attempts:
            sleep(delay)
    return None


def save_progress(path, payload):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def read_progress(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SafeError("进度文件不存在或损坏") from exc
