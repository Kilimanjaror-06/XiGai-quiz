# -*- coding: utf-8 -*-
"""题库构建：将 13 份 Markdown 练习题解析为结构化 JSON，并注入单文件 HTML 模板。

用法:
    python build.py             # 解析 + 生成 index.html
    python build.py --dry-run   # 只解析并输出报告，不生成 html
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

SRC = Path(r"E:\xwechat_files\wxid_qo4mt2ytrq9h22_8060\msg\file\2026-12")
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "build"
TEMPLATE = OUT_DIR / "template.html"
SITE = ROOT / "index.html"
EXTRA_DIR = ROOT / "extra"      # 随堂练习等补充题目，文件名以章节号开头，如 6-随堂练习.md

# ---------------------------------------------------------------- 章节元数据
# 教材章名按《习近平新时代中国特色社会主义思想概论》(2023 版) 目录补齐
CHAPTERS = {
    "0":  "导论",
    "1":  "第一章 新时代坚持和发展中国特色社会主义",
    "2":  "第二章 以中国式现代化全面推进中华民族伟大复兴",
    "3":  "第三章 坚持党的领导",
    "4":  "第四章 坚持以人民为中心",
    "5":  "第五章 全面深化改革开放",
    "6":  "第六章 推动高质量发展",
    "10": "第十章 建设社会主义文化强国",
    "13": "第十三章 维护和塑造国家安全",
    "14": "第十四章 建设巩固国防和强大人民军队",
    "15": "第十五章 坚持“一国两制”和推进祖国完全统一",
    "16": "第十六章 中国特色大国外交和推动构建人类命运共同体",
    "17": "第十七章 全面从严治党",
}
ORDER = ["0", "1", "2", "3", "4", "5", "6", "10", "13", "14", "15", "16", "17"]

# 原文错别字 / 排版修正（只做无歧义的硬伤修正）
FIXES = [
    ("社会主义场经济", "社会主义市场经济"),   # 第六章多选5
    ("乘持的周边外交理念", "秉持的周边外交理念"),  # 第十六章单选2
    ('指出:"', '指出：“'),                    # 第十章单选2 半角引号
    ('强调:"', '强调：“'),
]

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
RE_QUESTION = re.compile(r"^(\d{1,3})\s*[.、]\s*(.*)$")
RE_OPTION = re.compile(r"^([A-E])\s*[.、]\s*(.*)$")
RE_OPT_SPLIT = re.compile(r"\s+(?=[A-E][.、])")
RE_INLINE_OPT = re.compile(r"^([A-E])[.、]\s*(.*)$")

# 题型小标题必须整行匹配，避免把题干里含「单选题/多选题」字样的正文误判成标题
RE_SECTION = re.compile(
    r"^(?:[（(]?[一二三四五六七八九十]{1,3}[）)]?[、.]?\s*)?"
    r"(单选题|单项选择题|多选题|多项选择题|多项选择)"
    r"(?:\s*[（(][^）)]*[）)])?\s*$"
)


def norm(line: str) -> str:
    """归一化一行：去加粗、去 markdown 转义、统一标点。"""
    s = line.replace("\uFEFF", "").replace("\u3000", " ").strip()
    s = s.replace("**", "")
    s = s.lstrip("#").strip()
    s = re.sub(r"\\([.\-_*()\[\]])", r"\1", s)      # 3\. -> 3.
    s = s.replace("．", ".")                        # 全角句点 -> 半角
    s = re.sub(r"[(]\s*[)]", "（ ）", s)            # ( ) -> （ ）
    s = re.sub(r"（\s*）", "（ ）", s)               # 空括号统一
    s = re.sub(r"_{2,}", "______", s)               # 填空下划线统一
    for a, b in FIXES:
        s = s.replace(a, b)
    return s.strip()


def section_of(s: str):
    """判断是否为题型小标题。返回 'single' / 'multi' / None。"""
    s = s.strip()
    if not s or len(s) > 30:
        return None
    m = RE_SECTION.match(s)
    if not m:
        return None
    return "multi" if "多" in m.group(1) else "single"


def chapter_id(path: Path):
    m = re.match(r"^(\d+)", path.name)
    if m:
        cid = str(int(m.group(1)))   # "00" -> "0"
        return cid if cid in ORDER else None
    if "第十七章" in path.name:
        return "17"
    return None


def parse_file(path: Path):
    ch = chapter_id(path)
    lines = [norm(x) for x in path.read_text(encoding="utf-8").splitlines()]
    qs = []
    cur = None
    mode = None
    expect_new = False   # 刚读完答案/解析/题型行，下一行很可能是新题（即使题号后无标点）

    def flush():
        nonlocal cur
        if cur is not None:
            qs.append(cur)
            cur = None

    def start_question(no: int, stem: str):
        nonlocal cur, expect_new
        flush()
        cur = {"no": no, "sec": mode, "stem": stem, "opts": {}, "ans_raw": "", "exp": ""}
        expect_new = False

    for s in lines:
        if not s:
            continue

        # 1) 答案
        m = re.match(r"^(?:正确)?答案\s*[：:]\s*(.*)$", s)
        if m:
            if cur is not None:
                cur["ans_raw"] = m.group(1).strip()
            expect_new = True
            continue

        # 2) 解析
        m = re.match(r"^(?:答案)?解析\s*[：:]\s*(.*)$", s)
        if m:
            body = m.group(1).strip()
            if cur is not None:
                cur["exp"] = (cur["exp"] + "\n" + body).strip() if cur["exp"] else body
                cur["_exp_seen"] = True
            expect_new = True
            continue

        # 3) 题型标记行（部分文件逐题标注，仅作参考）
        if s.startswith("题型"):
            expect_new = True
            continue

        # 4) 题型小标题
        sec = section_of(s)
        if sec and "章" not in s and len(s) <= 30:
            mode = sec
            continue

        # 5) 新题目（标准写法：题号 + 标点）
        m = RE_QUESTION.match(s)
        if m and mode is not None:
            no, stem = int(m.group(1)), m.group(2).strip()
            if len(stem) >= 4:
                start_question(no, stem)
                continue

        # 5b) 新题目（题号后缺标点，如「5我国非公有制经济…」）
        if expect_new and cur is not None:
            m2 = re.match(r"^(\d{1,2})(?=[\u4e00-\u9fa5])", s)
            if m2 and len(s) >= 10:
                start_question(int(m2.group(1)), s[len(m2.group(1)):].strip())
                continue

        if cur is None:
            continue

        # 6) 选项（可能一行多个）
        if RE_OPTION.match(s):
            parts = RE_OPT_SPLIT.split(s) if RE_OPT_SPLIT.search(s) else [s]
            for part in parts:
                mo = RE_INLINE_OPT.match(part.strip())
                if mo:
                    cur["opts"][mo.group(1)] = mo.group(2).strip()
            continue

        # 7) ①②③ 条目：并入题干
        if s[0] in CIRCLED:
            cur["stem"] = cur["stem"] + "\n" + s
            continue

        # 8) 其余：解析续行 / 题干续行
        if cur.get("_exp_seen"):
            cur["exp"] = (cur["exp"] + "\n" + s).strip()
        else:
            cur["stem"] = (cur["stem"] + s).strip()

    flush()
    return ch, qs


def letters(ans_raw: str):
    return sorted(set(re.findall(r"[A-E]", ans_raw.upper())))


def build():
    files = sorted(
        [p for p in SRC.glob("*.md") if chapter_id(p)],
        key=lambda p: ORDER.index(chapter_id(p)),
    )
    chapters = []
    problems = []
    total = 0

    for path in files:
        cid, raw_qs = parse_file(path)
        title = CHAPTERS[cid]
        short = "导论" if cid == "0" else title.split(" ")[0]
        questions = []

        for i, q in enumerate(raw_qs, start=1):
            ans = letters(q["ans_raw"])
            if not ans:
                problems.append(f"[{title}] 第{q['no']}题 缺答案：{q['stem'][:30]}")
            if not q["opts"]:
                problems.append(f"[{title}] 第{q['no']}题 无选项：{q['stem'][:30]}")
            unknown = [a for a in ans if a not in q["opts"]]
            if unknown:
                problems.append(
                    f"[{title}] 第{q['no']}题 答案含不存在的选项 {unknown}（有 {list(q['opts'])}）"
                )
            if len(q["opts"]) < 2:
                problems.append(f"[{title}] 第{q['no']}题 选项不足 2 个")
            if not q["exp"]:
                problems.append(f"[{title}] 第{q['no']}题 无解析")

            qtype = "multi" if len(ans) > 1 else "single"
            questions.append({
                "id": f"{cid}-{i}",
                "no": q["no"],
                "n": i,                       # 重排后的连续序号
                "sec": q["sec"],              # 原文所属区块
                "type": qtype,                # 按答案字母数判定的作答类型
                "stem": q["stem"],
                "opts": dict(sorted(q["opts"].items())),
                "ans": ans,
                "exp": q["exp"],
            })

        total += len(questions)
        chapters.append({
            "id": cid,
            "title": title,
            "short": short,
            "questions": questions,
        })

    # ---- 合并 extra/ 下的补充题目（随堂练习等） ----
    extra_files = []
    if EXTRA_DIR.exists():
        extra_files = sorted(p for p in EXTRA_DIR.glob("*.md") if chapter_id(p))
    by_id = {c["id"]: c for c in chapters}
    for path in extra_files:
        cid = chapter_id(path)
        ch = by_id.get(cid)
        if ch is None:
            problems.append(f"[extra] {path.name} 的章节号 {cid} 不在题库范围内，已跳过")
            continue
        _, raw_qs = parse_file(path)
        seq = 0
        for q in raw_qs:
            ans = letters(q["ans_raw"])
            if not ans or not q["opts"]:
                problems.append(f"[extra {path.name}] 第{q['no']}题 缺答案或选项，已跳过：{q['stem'][:30]}")
                continue
            unknown = [a for a in ans if a not in q["opts"]]
            if unknown:
                problems.append(f"[extra {path.name}] 第{q['no']}题 答案含不存在的选项 {unknown}，已跳过")
                continue
            seq += 1
            ch["questions"].append({
                "id": f"{cid}-x{seq}",
                "no": q["no"],
                "n": 0,
                "sec": q["sec"],
                "type": "multi" if len(ans) > 1 else "single",
                "stem": q["stem"],
                "opts": dict(sorted(q["opts"].items())),
                "ans": ans,
                "exp": q["exp"],
            })

    # ---- 统一重排显示序号 ----
    for ch in chapters:
        for idx, q in enumerate(ch["questions"], start=1):
            q["n"] = idx
        total = sum(len(c["questions"]) for c in chapters)

    # 重复考点标记（人工确认过的语义重复）
    DUP = {"0-1": "dupe-A", "3-1": "dupe-A", "0-2": "dupe-B", "17-6": "dupe-B"}
    for ch in chapters:
        for q in ch["questions"]:
            if q["id"] in DUP:
                q["dup"] = DUP[q["id"]]

    payload = {
        "meta": {
            "title": "习近平新时代中国特色社会主义思想概论 · 刷题",
            "version": "2026.12",
            "source": "2026 年修 课后练习题（13 份 Markdown）",
        },
        "chapters": chapters,
        "stats": {
            "chapters": len(chapters),
            "questions": total,
            "single": sum(1 for c in chapters for q in c["questions"] if q["type"] == "single"),
            "multi": sum(1 for c in chapters for q in c["questions"] if q["type"] == "multi"),
        },
    }
    return payload, problems, files


def render(payload):
    if not TEMPLATE.exists():
        raise SystemExit(f"缺少模板：{TEMPLATE}")
    html = TEMPLATE.read_text(encoding="utf-8")
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if "</script" in blob.lower():
        raise SystemExit("题库文本中出现 </script，需要转义")
    if "__QB_JSON__" not in html:
        raise SystemExit("模板缺少 __QB_JSON__ 占位符")
    html = html.replace("__QB_JSON__", blob)
    SITE.write_text(html, encoding="utf-8")
    return SITE


def main():
    dry = "--dry-run" in sys.argv
    payload, problems, files = build()
    st = payload["stats"]

    report = []
    report.append("=" * 60)
    report.append("题库解析报告")
    report.append("=" * 60)
    report.append(f"源文件 {len(files)} 个 | 章节 {st['chapters']} 个 | 题目 {st['questions']} 道"
                  f"（单选 {st['single']} / 多选 {st['multi']}）")
    report.append("")
    for ch in payload["chapters"]:
        qs = ch["questions"]
        s = sum(1 for q in qs if q["type"] == "single")
        m = len(qs) - s
        report.append(f"  {ch['short']:<6} {len(qs):>3} 题  (单选 {s:>2} / 多选 {m:>2})  {ch['title']}")
    report.append("")
    if problems:
        report.append(f"待确认 {len(problems)} 处：")
        report.extend("  · " + p for p in problems)
    else:
        report.append("✅ 无异常：每题均有选项、答案合法、解析齐全")

    text = "\n".join(report)
    print(text)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "report.txt").write_text(text, encoding="utf-8")
    (OUT_DIR / "questions.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    if not dry:
        out = render(payload)
        size = out.stat().st_size / 1024
        print(f"\n✅ 已生成 {out}  ({size:.0f} KB)")


if __name__ == "__main__":
    main()
