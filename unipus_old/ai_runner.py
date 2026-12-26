"""DeepSeek 模式下的旧版 U 校园页面读取、选项点击与提交。

U 校园页面交互使用 Playwright + 本机 Edge，并强制绕过代理直连（旧版站点
在代理出口会返回 403）。模型调用在 deepseek.py，用 OpenAI 兼容接口。
"""

from __future__ import annotations

import time

from .core import SafeError


def _norm(text):
    return " ".join(str(text or "").replace("\u00a0", " ").split())


def dismiss_known_popups(page, max_rounds=10):
    """关闭旧版课程页首次进入时的‘鼠标取词’、提示弹层等。"""

    for _ in range(max_rounds):
        clicked = False
        for label in ("我知道了", "I got it!", "确定"):
            try:
                loc = page.get_by_text(label, exact=True)
                count = loc.count()
            except Exception:
                continue
            for i in range(count):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        el.click(timeout=1500)
                        page.wait_for_timeout(350)
                        clicked = True
                        break
                except Exception:
                    continue
            if clicked:
                break
        if not clicked:
            break
    try:
        page.mouse.move(3, 3)
    except Exception:
        pass


_EXTRACT_CHOICE_JS = r"""
() => {
  const norm = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const all = Array.from(document.querySelectorAll('div[class^="option-"]'));
  const options = [];
  all.forEach((el, domIndex) => {
    const order = Array.from(el.children).find((c) => (c.className || '').toString().startsWith('optionOrderText-'));
    const textEl = Array.from(el.children).find((c) => (c.className || '').toString().startsWith('optionText-'));
    if (!order || !textEl) return;
    const letter = norm(order.innerText).toUpperCase().replace(/[^A-Z]/g, '');
    if (letter.length === 1) options.push({ letter, text: norm(textEl.innerText), domIndex });
  });
  const dirs = Array.from(new Set(
    Array.from(document.querySelectorAll('.direction-wrapper'))
      .map((el) => norm(el.innerText)).filter(Boolean)
  ));
  return { direction: dirs.join('\n'), options };
}
"""


def extract_choice_question(page):
    data = page.evaluate(_EXTRACT_CHOICE_JS)
    direction = _norm(data.get("direction") or "")
    options = []
    seen = set()
    for item in data.get("options") or []:
        letter = str(item.get("letter") or "").upper()
        if len(letter) != 1 or letter in seen:
            continue
        seen.add(letter)
        options.append(
            {"letter": letter, "text": _norm(item.get("text") or ""), "dom_index": int(item.get("domIndex", -1))}
        )
    options.sort(key=lambda x: x["letter"])
    return {"direction": direction, "options": options}


_EXTRACT_CHOICE_GROUPS_JS = r"""
() => {
  const norm = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const all = Array.from(document.querySelectorAll('div[class^="option-"]'));
  const indexOf = new Map(all.map((el, i) => [el, i]));
  const groups = [];
  const groupIndex = new Map();
  for (const el of all) {
    const order = Array.from(el.children).find((c) => String(c.className || '').startsWith('optionOrderText-'));
    const textEl = Array.from(el.children).find((c) => String(c.className || '').startsWith('optionText-'));
    if (!order || !textEl) continue;
    const item = el.closest('[class^="questionItem-"]');
    const scope = item || document.querySelector('[class^="questionWrapper-"]') || document.body;
    if (!groupIndex.has(scope)) {
      groupIndex.set(scope, groups.length);
      const textNode = scope.querySelector ? scope.querySelector('[class^="questionText-"]') : null;
      groups.push({
        question: norm(textNode ? textNode.innerText : ''),
        options: [],
      });
    }
    const g = groups[groupIndex.get(scope)];
    const letter = norm(order.innerText).toUpperCase().replace(/[^A-Z]/g, '');
    if (letter.length === 1) {
      g.options.push({letter, text: norm(textEl.innerText), domIndex: indexOf.get(el)});
    }
  }
  const dirs = Array.from(new Set(
    Array.from(document.querySelectorAll('.direction-wrapper'))
      .map((el) => norm(el.innerText)).filter(Boolean)
  ));
  const material = Array.from(document.querySelectorAll('[class^="textMaterial-"]'))
    .filter(visible).map((el) => String(el.innerText || '').trim()).filter(Boolean).join('\n');
  return { direction: dirs.join('\n'), groups, material };
}
"""


def extract_choice_groups(page):
    """提取页面上全部选择题组（一页可能有多道题，如 Unit test Vocabulary）。"""
    data = page.evaluate(_EXTRACT_CHOICE_GROUPS_JS)
    groups = []
    for i, raw in enumerate(data.get("groups") or [], 1):
        options = []
        seen = set()
        for item in raw.get("options") or []:
            letter = str(item.get("letter") or "").upper()
            if len(letter) != 1 or letter in seen:
                continue
            seen.add(letter)
            options.append(
                {
                    "letter": letter,
                    "text": _norm(item.get("text") or ""),
                    "dom_index": int(item.get("domIndex", -1)),
                }
            )
        options.sort(key=lambda x: x["letter"])
        if options:
            groups.append({"number": i, "question": _norm(raw.get("question") or ""), "options": options})
    material = str(data.get("material") or "")
    # 去掉多余空行但保留段落边界，便于模型理解阅读原文。
    material = "\n".join(line.strip() for line in material.splitlines() if line.strip())
    if not material and groups:
        material = _fallback_reading_material(page)
    return {"direction": _norm(data.get("direction") or ""), "groups": groups, "material": material}


def _fallback_reading_material(page):
    """旧版阅读匹配题的原文有时不在 textMaterial 中，而在 combinationWrap 的文本列。"""

    try:
        text = page.evaluate(
            r"""
            () => {
              const visible = (el) => {
                if (!el) return false;
                const st = window.getComputedStyle(el);
                if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
              };
              let best = '';
              for (const w of Array.from(document.querySelectorAll('[class*="combinationWrap"]')).filter(visible)) {
                for (const child of Array.from(w.children).filter(visible)) {
                  if (child.querySelector('[class*="sequence-pc--sequence-table"]')) continue;
                  const t = String(child.innerText || '').trim();
                  if (t.length > best.length && t.length > 200) best = t;
                }
                if (best.length > 200) break;
              }
              if (!best) {
                for (const c of Array.from(document.querySelectorAll('[class^="questions--component-"]')).filter(visible)) {
                  if (c.querySelector('[class*="sequence-pc--sequence-table"]')) continue;
                  const t = String(c.innerText || '').trim();
                  if (t.length > best.length && t.length > 200) best = t;
                }
              }
              return best;
            }
            """
        )
        return "\n".join(line.strip() for line in str(text or "").splitlines() if line.strip())
    except Exception:
        return ""


_EXTRACT_CHECKBOX_GROUPS_JS = r"""
() => {
  const norm = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const allInputs = Array.from(document.querySelectorAll('input[type="checkbox"]'));
  const items = Array.from(document.querySelectorAll('[class*="MultipleChoice--checkbox-item"]')).filter(visible);
  const groups = [];
  const groupMap = new Map();
  for (const item of items) {
    const input = item.querySelector('input[type="checkbox"]');
    if (!input) continue;
    const scope = item.closest('[class*="questions--questionDefault"]') || item.closest('[class^="questionWrapper-"]') || item.parentElement;
    if (!groupMap.has(scope)) {
      groupMap.set(scope, groups.length);
      groups.push({question: norm(scope ? scope.innerText : ''), options: []});
    }
    const letterEl = item.querySelector('[class*="MultipleChoice--checkbox-opt"]');
    const contentEl = item.querySelector('[class*="MultipleChoice--checkbox-content"]') || item;
    let letter = norm(letterEl ? letterEl.innerText : '').toUpperCase().replace(/[^A-Z]/g, '');
    if (letter.length !== 1) continue;
    let text = norm(contentEl.innerText);
    text = text.replace(new RegExp('^' + letter + '\\s*[.、．]?\\s*'), '');
    groups[groupMap.get(scope)].options.push({
      letter,
      text,
      domIndex: allInputs.indexOf(input),
      checked: Boolean(input.checked),
    });
  }
  const dirs = Array.from(new Set(Array.from(document.querySelectorAll('.direction-wrapper'))
    .map((el) => norm(el.innerText)).filter(Boolean)));
  const material = Array.from(document.querySelectorAll('[class^="textMaterial-"]'))
    .filter(visible).map((el) => String(el.innerText || '').trim()).filter(Boolean).join('\n');
  return {direction: dirs.join('\n'), groups, material};
}
"""


def extract_checkbox_groups(page):
    """提取旧版 CSS Modules 复选组（如 Warm up 投选、Self-reflection）。"""

    data = page.evaluate(_EXTRACT_CHECKBOX_GROUPS_JS)
    groups = []
    for i, raw in enumerate(data.get("groups") or [], 1):
        options = []
        seen = set()
        for item in raw.get("options") or []:
            letter = str(item.get("letter") or "").upper()
            if len(letter) != 1 or letter in seen:
                continue
            seen.add(letter)
            options.append(
                {
                    "letter": letter,
                    "text": _norm(item.get("text") or ""),
                    "dom_index": int(item.get("domIndex", -1)),
                    "checked": bool(item.get("checked")),
                }
            )
        options.sort(key=lambda x: x["letter"])
        if options:
            groups.append(
                {"number": i, "question": str(raw.get("question") or "").strip(), "options": options}
            )
    material = "\n".join(
        line.strip() for line in str(data.get("material") or "").splitlines() if line.strip()
    )
    if not material:
        material = _fallback_reading_material(page)
    return {
        "direction": _norm(data.get("direction") or ""),
        "groups": groups,
        "material": material,
        "checkbox": True,
    }


def _checked_checkbox_indexes(page):
    return page.evaluate(
        r"""
        () => Array.from(document.querySelectorAll('input[type="checkbox"]'))
          .map((el, i) => ({i, checked: Boolean(el.checked)}))
          .filter((x) => x.checked).map((x) => x.i)
        """
    )


def click_checkbox_answers(page, options, answers):
    """设置复选组真实 checked 状态，并校验所有项与模型答案一致。"""

    inputs = page.locator('input[type="checkbox"]')
    desired = set(answers)
    for opt in options:
        idx = int(opt["dom_index"])
        inp = inputs.nth(idx)
        should = opt["letter"] in desired
        if bool(inp.is_checked()) != should:
            inp.evaluate("(el) => el.click()")
            page.wait_for_timeout(120)
        if bool(inp.is_checked()) != should:
            raise SafeError(f"复选框 {opt['letter']} 未能切换到期望状态")
    expected = sorted(int(o["dom_index"]) for o in options if o["letter"] in desired)
    actual = sorted(_checked_checkbox_indexes(page))
    if actual != expected:
        raise SafeError(f"复选框状态与答案不一致：期望 {expected}，实际 {actual}")
    return True


_EXTRACT_RADIO_GROUPS_JS = r"""
() => {
  const norm = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const radios = Array.from(document.querySelectorAll('input[type="radio"]'));
  const groups = [];
  const groupMap = new Map();
  radios.forEach((radio, idx) => {
    const name = radio.name || ('radio-' + idx);
    if (!groupMap.has(name)) {
      groupMap.set(name, groups.length);
      const ul = radio.closest('ul[class*="single-choice--options"], ul');
      let question = '';
      if (ul && ul.previousElementSibling) question = norm(ul.previousElementSibling.innerText);
      if (!question) {
        const holder = radio.closest('li')?.parentElement?.parentElement || radio.parentElement;
        question = norm(holder ? holder.innerText : '');
      }
      groups.push({question, options: []});
    }
    const li = radio.closest('li') || radio.parentElement;
    let letter = String(radio.value || '').trim().toUpperCase();
    if (!/^[A-Z]$/.test(letter)) {
      const idxEl = li ? li.querySelector('[class*="single-choice--index"]') : null;
      letter = norm(idxEl ? idxEl.innerText : '').replace(/[^A-Z]/g, '');
    }
    let text = '';
    const contentEl = li ? li.querySelector('[class*="single-choice--content"]') : null;
    if (contentEl) text = norm(contentEl.innerText);
    if (!text && li) text = norm(li.innerText).replace(new RegExp('^' + letter + '\\s*[.、．]?\\s*'), '');
    if (letter) {
      groups[groupMap.get(name)].options.push({
        letter, text, domIndex: idx, checked: Boolean(radio.checked), name,
      });
    }
  });
  const dirs = Array.from(new Set(Array.from(document.querySelectorAll('.direction-wrapper'))
    .map((el) => norm(el.innerText)).filter(Boolean)));
  const material = Array.from(document.querySelectorAll('[class^="textMaterial-"]'))
    .filter(visible).map((el) => String(el.innerText || '').trim()).filter(Boolean).join('\n');
  return {direction: dirs.join('\n'), groups: groups.filter((g) => g.options.length), material};
}
"""


def extract_radio_groups(page):
    """提取旧版 single-choice--options 单选按钮组（Self-reflection 量表等）。"""

    data = page.evaluate(_EXTRACT_RADIO_GROUPS_JS)
    groups = []
    for i, raw in enumerate(data.get("groups") or [], 1):
        options = []
        for item in raw.get("options") or []:
            letter = str(item.get("letter") or "").upper()
            if len(letter) == 1:
                options.append(
                    {
                        "letter": letter,
                        "text": str(item.get("text") or "").strip(),
                        "dom_index": int(item.get("domIndex", -1)),
                        "checked": bool(item.get("checked")),
                        "name": str(item.get("name") or ""),
                    }
                )
        options.sort(key=lambda x: x["letter"])
        if options:
            groups.append(
                {"number": i, "question": str(raw.get("question") or "").strip(), "options": options}
            )
    material = "\n".join(
        line.strip() for line in str(data.get("material") or "").splitlines() if line.strip()
    )
    if not material:
        material = _fallback_reading_material(page)
    return {
        "direction": _norm(data.get("direction") or ""),
        "groups": groups,
        "material": material,
        "radio": True,
    }


def click_radio_answers(page, groups, answers_list):
    """按组点击 radio 并校验每组的唯一选中项。"""

    radios = page.locator('input[type="radio"]')
    for group, answers in zip(groups, answers_list):
        if len(answers) != 1:
            raise SafeError(f"单选组返回了多个答案：{answers}")
        target = answers[0]
        names = {o.get("name") for o in group["options"] if o.get("name")}
        for opt in group["options"]:
            idx = int(opt["dom_index"])
            inp = radios.nth(idx)
            should = opt["letter"] == target
            if bool(inp.is_checked()) != should:
                if should:
                    inp.evaluate("(el) => el.click()")
                    page.wait_for_timeout(120)
            if bool(inp.is_checked()) != should:
                raise SafeError(f"单选组 {group.get('number')} 的选项 {opt['letter']} 状态不符")
    return True


_EXTRACT_SEQUENCE_JS = r"""
() => {
  const norm = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const table = document.querySelector('[class*="sequence-pc--sequence-table"]');
  if (!table) return null;
  const rows = [];
  const optionsMap = new Map();
  let i = 0;
  for (const tr of Array.from(table.querySelectorAll('tbody tr'))) {
    if (!visible(tr)) continue;
    i += 1;
    const tds = Array.from(tr.querySelectorAll('td'));
    const label = tds.length ? norm(tds[0].innerText) : '';
    const card = tr.querySelector('[class*="sequence-pc-card--item"]');
    let letter = '';
    let text = '';
    if (card) {
      const cap = card.querySelector('[class*="caption-item"]');
      letter = norm(cap ? cap.innerText : '').toUpperCase().replace(/[^A-Z]/g, '');
      text = norm(card.innerText).replace(new RegExp('^' + letter + '\\s*[.、．]?\\s*'), '');
      if (letter && !optionsMap.has(letter)) optionsMap.set(letter, {letter, text});
    }
    rows.push({number: i, label, current_letter: letter, current_text: text});
  }
  const dirs = Array.from(new Set(Array.from(document.querySelectorAll('.direction-wrapper'))
    .map((el) => norm(el.innerText)).filter(Boolean)));
  const material = Array.from(document.querySelectorAll('[class^="textMaterial-"]'))
    .filter(visible).map((el) => String(el.innerText || '').trim()).filter(Boolean).join('\n');
  return {
    direction: dirs.join('\n'),
    rows,
    options: Array.from(optionsMap.values()).sort((a, b) => a.letter.localeCompare(b.letter)),
    material,
  };
}
"""


def extract_sequence_question(page):
    """提取旧版 sequence-pc 拖拽表格：行标签、当前卡片顺序、全部卡片选项。"""

    data = page.evaluate(_EXTRACT_SEQUENCE_JS)
    if not data:
        return {"direction": "", "rows": [], "options": [], "material": ""}
    rows = []
    for raw in data.get("rows") or []:
        rows.append(
            {
                "number": int(raw.get("number", len(rows) + 1)),
                "label": str(raw.get("label") or "").strip(),
                "current_letter": str(raw.get("current_letter") or "").upper(),
                "current_text": str(raw.get("current_text") or ""),
            }
        )
    options = []
    for raw in data.get("options") or []:
        letter = str(raw.get("letter") or "").upper()
        if len(letter) == 1 and letter not in {o["letter"] for o in options}:
            options.append({"letter": letter, "text": str(raw.get("text") or "").strip()})
    options.sort(key=lambda x: x["letter"])
    material = "\n".join(
        line.strip() for line in str(data.get("material") or "").splitlines() if line.strip()
    )
    if not material:
        material = _fallback_reading_material(page)
    return {
        "direction": _norm(data.get("direction") or ""),
        "rows": rows,
        "options": options,
        "material": material,
    }


def sequence_current_order(page):
    return [r.get("current_letter") or "" for r in extract_sequence_question(page)["rows"]]


def drag_sequence_to_order(page, target_letters, timeout_s=30):
    """用 Playwright 原生 drag_to 逐位交换，把 sequence-pc 卡片排到目标顺序。"""

    target = [str(x).upper() for x in target_letters]
    deadline = time.time() + timeout_s
    cards_selector = '[class*="sequence-pc-card--item"]'
    while time.time() < deadline:
        current = sequence_current_order(page)
        if current == target:
            return True
        moved = False
        for pos, letter in enumerate(target):
            if pos >= len(current) or current[pos] == letter:
                continue
            if letter not in current:
                raise SafeError(f"当前排序题找不到目标卡片 {letter}")
            src_idx = current.index(letter)
            cards = page.locator(cards_selector)
            try:
                cards.nth(src_idx).drag_to(cards.nth(pos), timeout=8000)
            except Exception as exc:
                raise SafeError(f"拖拽排序卡片 {letter} 失败：{type(exc).__name__}") from exc
            page.wait_for_timeout(650)
            moved = True
            break
        if not moved:
            break
    current = sequence_current_order(page)
    if current != target:
        raise SafeError(f"排序未达到模型目标顺序：期望 {target}，实际 {current}")
    return True


_EXTRACT_TEXT_JS = r"""
() => {
  const visible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const wraps = Array.from(document.querySelectorAll('[class^="questionWrapper-"]')).filter(visible);
  const dirs = Array.from(new Set(Array.from(document.querySelectorAll('.direction-wrapper')).filter(visible)
    .map((el) => String(el.innerText || '').trim()).filter(Boolean)));
  const mats = Array.from(document.querySelectorAll('[class^="textMaterial-"]')).filter(visible)
    .map((el) => String(el.innerText || '').replace(/\u00a0/g, ' ').replace(/\t+/g, '\t').trim()).filter(Boolean);
  let text = wraps.map((el) => el.innerText || '').join('\n');
  text = text.replace(/\s*提\s*交\s*$/, '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  text = [...dirs, ...mats, text].join('\n\n');
  const fieldSelector = [
    'input.input-answer', 'textarea', 'input.fill-blank--bc-input-DelG1',
    '.fe-scoop input:not([type="hidden"])', '.comp-abs-input input',
    '.blankinput', 'input[type="text"]', 'input:not([type])',
  ].join(', ');
  const fields = Array.from(new Set(Array.from(document.querySelectorAll(fieldSelector))))
    .filter(visible)
    .filter((el) => !el.closest('.video-js, .popupBox, header, nav, [class*="menuline"], [class*="menu--"]'));
  return {
    text: text,
    fields: fields.map((el) => ({
      tag: el.tagName,
      placeholder: el.getAttribute('placeholder') || '',
      value: el.value || '',
      maxlength: el.getAttribute('maxlength') || '',
    })),
  };
}
"""


def extract_text_question(page):
    data = page.evaluate(_EXTRACT_TEXT_JS)
    text = str(data.get("text") or "").strip()
    fields = list(data.get("fields") or [])
    if fields and len(text) < 300:
        fb = _fallback_reading_material(page)
        if fb and fb[:80] not in text:
            text = (fb + "\n\n" + text).strip()
    return {"text": text, "fields": fields}


_VISIBLE_TEXT_FIELD_SELECTOR = (
    'input.input-answer:visible, textarea:visible, input.fill-blank--bc-input-DelG1:visible, '
    'input.blankinput:visible, .fe-scoop input:not([type="hidden"]):visible, '
    '.comp-abs-input input:visible, input[type="text"]:visible, input:not([type]):visible'
)


def _visible_text_fields(page):
    return page.locator(_VISIBLE_TEXT_FIELD_SELECTOR)


def fill_text_fields(page, answers):
    """按 DOM 顺序填写 input.input-answer / textarea，并回读确认。"""

    fields = _visible_text_fields(page)
    count = fields.count()
    if count != len(answers):
        raise SafeError(f"页面输入框数量({count})与模型答案数量({len(answers)})不一致")
    for i, value in enumerate(answers):
        field = fields.nth(i)
        field.fill(str(value), timeout=5000)
        page.wait_for_timeout(80)
        actual = field.input_value(timeout=3000)
        if actual.strip() != str(value).strip():
            raise SafeError(f"第 {i + 1} 个输入框回读内容与模型答案不一致")
    return True


def click_answers(page, options, answers):
    """点击模型给出的选项并确认它们都进入激活状态。"""

    by_letter = {o["letter"]: o for o in options}
    for letter in answers:
        opt = by_letter.get(letter)
        if not opt:
            raise SafeError("模型答案不在页面选项中")
        locator = page.locator('div[class^="option-"]').nth(opt["dom_index"])
        before = locator.get_attribute("class") or ""
        if "activeOption" not in before:
            locator.click(timeout=5000)
            page.wait_for_timeout(180)
        after = locator.get_attribute("class") or ""
        if "activeOption" not in after:
            raise SafeError(f"选项 {letter} 点击后未进入选中状态")
    return True


def _active_letters(page):
    return page.evaluate(
        r"""
        () => {
          const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim().toUpperCase();
          return Array.from(document.querySelectorAll('div[class^="option-"]'))
            .filter((el) => String(el.className || '').includes('activeOption'))
            .map((el) => {
              const order = Array.from(el.children).find((c) => (c.className || '').toString().startsWith('optionOrderText-'));
              return order ? norm(order.innerText).replace(/[^A-Z]/g, '') : '';
            }).filter(Boolean);
        }
        """
    )


def _active_option_indexes(page):
    return page.evaluate(
        r"""
        () => Array.from(document.querySelectorAll('div[class^="option-"]'))
          .map((el, i) => ({i, active: String(el.className || '').includes('activeOption')}))
          .filter((x) => x.active).map((x) => x.i)
        """
    )


def _find_submit_button(page):
    buttons = page.locator("button")
    for i in range(buttons.count() - 1, -1, -1):
        btn = buttons.nth(i)
        try:
            if not btn.is_visible():
                continue
            text = _norm(btn.inner_text()).replace(" ", "")
            if text in ("提交", "交卷", "提交答案"):
                return btn
        except Exception:
            continue
    return None


def _click_visible_text(page, labels):
    for label in labels:
        try:
            loc = page.get_by_text(label, exact=True)
            for i in range(loc.count()):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        el.click(timeout=1200)
                        return label
                except Exception:
                    continue
        except Exception:
            continue
    return None


def _submit_and_wait(page, responses, timeout_s=25):
    button = _find_submit_button(page)
    if button is None:
        raise SafeError("未找到‘提交’按钮")
    button.click(timeout=5000)
    deadline = time.time() + timeout_s
    confirm_clicked = False
    while time.time() < deadline:
        page.wait_for_timeout(500)
        if responses:
            break
        if not confirm_clicked:
            label = _click_visible_text(page, ("确认提交", "确定提交", "继续提交", "立即提交", "确认", "确定"))
            if label:
                confirm_clicked = True
                page.wait_for_timeout(500)
    if not responses:
        return {"captured": False, "submitted": True, "message": "已点击提交，但未捕获到提交接口响应"}
    response = responses[-1]
    result = {"captured": True, "http_status": response.status}
    try:
        body = response.json()
        data = body.get("data") if isinstance(body, dict) else None
        answers = data.get("user_answers") if isinstance(data, dict) else None
        if isinstance(answers, dict):
            vals = list(answers.values())
            result["answers_count"] = len(vals)
            result["correct_count"] = sum(1 for v in vals if isinstance(v, dict) and v.get("isRight") is True)
            result["all_right"] = result["correct_count"] == len(vals) and bool(vals)
        result["code"] = body.get("code") if isinstance(body, dict) else None
        result["message"] = body.get("msg") or body.get("message") if isinstance(body, dict) else None
    except Exception as exc:
        result["body_error"] = type(exc).__name__
    return result


def solve_task(task_url, state_path, client, submit=False, headless=True, timeout_ms=45000):
    """打开旧版任务页，读取选择题或填空题并调用 DeepSeek；submit=True 才写入并提交。"""

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(

            headless=bool(headless),
            args=["--no-proxy-server", "--proxy-bypass-list=*", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"],
        )
        context = browser.new_context(
            storage_state=str(state_path), viewport={"width": 1440, "height": 1050}, locale="zh-CN"
        )
        try:
            context.grant_permissions(["microphone", "camera"])
        except Exception:
            pass
        page = context.new_page()
        responses = []

        def on_response(resp):
            try:
                if resp.request.method == "POST" and "/course/api/v3/submit" in resp.url:
                    responses.append(resp)
            except Exception:
                pass

        page.on("response", on_response)
        try:
            response = page.goto(task_url, wait_until="domcontentloaded", timeout=timeout_ms)
            if response is not None and response.status >= 400:
                raise SafeError(f"旧版任务页返回 HTTP {response.status}；请确认已直连且登录态有效")
            page.wait_for_timeout(4000)
            if "login" in page.url.lower() or "sso" in page.url.lower():
                raise SafeError("登录态可能已失效（被跳转到登录页）；请先运行 login")
            dismiss_known_popups(page)
            # 等待选项型或输入框型控件出现（旧版不同题型用不同控件）。
            deadline = time.time() + 15
            choice_data = None
            text_question = None
            while time.time() < deadline:
                choice = extract_choice_groups(page)
                textq = extract_text_question(page)
                if choice["groups"] or textq["fields"]:
                    choice_data, text_question = choice, textq
                    break
                page.wait_for_timeout(500)
            if choice_data is None:
                raise SafeError("当前页面未识别到可作答的选择题选项或输入框；该题型尚未适配")
            groups = choice_data["groups"]
            if groups and text_question["fields"]:
                raise SafeError("当前页面同时包含选项与输入框，混合题型暂未适配")
            page.wait_for_timeout(800)
            page.mouse.move(3, 3)
            if groups:
                if not choice_data["direction"] and not any(g["question"] for g in groups):
                    raise SafeError("未能从页面提取完整题干与选项")
                # 一页可能有多道独立选择题（例如 Unit test 的 10 道 Vocabulary）。
                # 逐题调用 DeepSeek，让每一题都返回自己的答案字母。
                material = choice_data.get("material") or ""
                for group in groups:
                    prompt = "\n".join(
                        x for x in (choice_data["direction"], material, group["question"]) if x
                    )
                    group["model_answers"] = client.answer_choice(prompt, group["options"])
                if len(groups) == 1:
                    model_answers = list(groups[0]["model_answers"])
                else:
                    model_answers = [",".join(g["model_answers"]) for g in groups]
                result = {
                    "task_url": task_url,
                    "kind": "choice",
                    "direction": choice_data["direction"] or "\n".join(g["question"] for g in groups),
                    "options": groups[0]["options"] if len(groups) == 1 else [],
                    "groups": groups,
                    "question_count": len(groups),
                    "context_chars": len(material),
                    "model_answers": model_answers,
                    "submitted": False,
                }
                if not submit:
                    result["mode"] = "dry-run"
                    return result
                expected_indexes = []
                for group in groups:
                    click_answers(page, group["options"], group["model_answers"])
                    for opt in group["options"]:
                        if opt["letter"] in group["model_answers"]:
                            expected_indexes.append(opt["dom_index"])
                active_indexes = _active_option_indexes(page)
                if sorted(active_indexes) != sorted(expected_indexes):
                    result["active_indexes"] = sorted(active_indexes)
                    raise SafeError(
                        f"页面选中项与模型答案不一致：期望选项索引 {sorted(expected_indexes)}，实际 {sorted(active_indexes)}"
                    )
            else:
                if not text_question["text"]:
                    raise SafeError("未能从页面提取题目文本")
                field_count = len(text_question["fields"])
                answers = client.answer_text(text_question["text"], field_count)
                result = {
                    "task_url": task_url,
                    "kind": "text",
                    "direction": text_question["text"],
                    "options": [],
                    "fields_count": field_count,
                    "model_answers": list(answers),
                    "submitted": False,
                }
                if not submit:
                    result["mode"] = "dry-run"
                    return result
                fill_text_fields(page, answers)
            confirm_result = _submit_and_wait(page, responses, timeout_s=25)
            result.update(confirm_result)
            result["mode"] = "live"
            result["submitted"] = True
            return result
        finally:
            try:
                browser.close()
            except Exception:
                pass


# 旧名保留兼容；新代码调用 solve_task。
solve_choice_task = solve_task
