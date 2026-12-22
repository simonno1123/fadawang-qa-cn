#!/usr/bin/env python3
"""法答网精选答问：采集、校验、检索。只用 Python 标准库（3.9+）。

  collect            从最高人民法院官网采集语料（已采集且完好的跳过）
  collect --from-dir D  改用浏览器另存的网页（文件名 <编号>.html）
  update             查找官网新发布的批次，采集并更新题目索引
  verify             校验本地语料是否完整、是否被改动
  search 词1 词2     按题检索，默认各词同时出现；--any 任一出现
  show 37-1          显示某题全文
  index              重新生成题目索引
  pack 输出.skill    打包（含已采集的语料）
"""
import argparse
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "data" / "batches.json"
INDEX = ROOT / "references" / "01-question-index.md"
CORPUS = ROOT / "references" / "corpus"
META = CORPUS / "_meta.json"
SITE = "https://www.court.gov.cn"
WS = re.compile("[\\s\u3000\u00a0\u200b\ufeff]+")
QUESTION = re.compile(r"^问题\s*(\d+)\s*[：:]\s*(.+)$")


# ---------- 基础 ----------

def squeeze(text):
    return WS.sub("", text)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))  # 固定 LF，避免 Windows 改写换行后指纹变化


def load_manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def save_manifest(m):
    m["batches"].sort(key=lambda b: b["batch"])
    write(MANIFEST, json.dumps(m, ensure_ascii=False, indent=1) + "\n")


def load_meta():
    return json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}


def corpus_file(batch):
    return CORPUS / f"第{batch:02d}批.md"


def page_url(article_id):
    return f"{SITE}/zixun/xiangqing/{article_id}.html"


def cn_number(s):
    if s.isdigit():
        return int(s)
    digits = {c: i for i, c in enumerate("零一二三四五六七八九")}
    total, current = 0, 0
    for c in s:
        if c == "百":
            total, current = total + (current or 1) * 100, 0
        elif c == "十":
            total, current = total + (current or 1) * 10, 0
        elif c in digits:
            current = digits[c]
        else:
            raise ValueError(f"无法识别批次号：{s}")
    return total + current


# ---------- 网页解析 ----------

class ZoomParser(HTMLParser):
    """取正文容器 <div id="zoom"> 的文字；<br>、段落结尾转为换行。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.found = False
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.depth:
            if tag == "div":
                self.depth += 1
            elif tag == "br":
                self.parts.append("\n")
            elif tag in ("script", "style"):
                self.skip += 1
        elif tag == "div" and dict(attrs).get("id") == "zoom" and not self.found:
            self.depth, self.found = 1, True

    def handle_startendtag(self, tag, attrs):
        if self.depth and tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag in ("p", "div"):
            self.parts.append("\n")
        if tag == "div":
            self.depth -= 1
        elif tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.parts.append(data)


def parse_page(html):
    p = ZoomParser()
    p.feed(html)
    p.close()
    if not p.found:
        raise ValueError("页面中没有正文容器（可能是访问受限页或官网改版）")
    text = "".join(p.parts)
    # 源码中的换行只是排版；统一按行清理
    lines = [re.sub("[ \t\r\u3000\u00a0]+", " ", x).strip(" \u200b\ufeff") for x in text.split("\n")]
    questions, current = [], None
    for line in filter(None, lines):
        m = QUESTION.match(line)
        if m:
            current = {"no": int(m.group(1)), "title": m.group(2).strip(), "body": []}
            questions.append(current)
        elif current:
            current["body"].append(line)
    if [q["no"] for q in questions] != list(range(1, len(questions) + 1)) or not questions:
        raise ValueError(f"题号不连续：{[q['no'] for q in questions]}")
    empty = [q["no"] for q in questions if not q["body"]]
    if empty:
        raise ValueError(f"以下题目没有正文：{empty}")
    date = re.search(r"发布时间[：:]\s*(\d{4}-\d{2}-\d{2})", html)
    return {"sha256": sha(squeeze(text)), "questions": questions, "date": date.group(1) if date else None}


def fetch(url, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (fadawang-qa-cn)"})
    for n in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8")
        except OSError as e:
            if n == tries:
                raise RuntimeError(f"访问失败：{url}：{e}") from e
            time.sleep(2 * n)


# ---------- 语料 ----------

def render_batch(b, page):
    head = [
        f"# 法答网精选答问 第{b['batch']}批" + (f"（{b['topic']}）" if b["topic"] else ""),
        "",
        f"- 发布：人民法院报，{b['date']}",
        f"- 官网：{page_url(b['id'])}",
        "- 性质：答疑意见，仅供学习、研究和参考，不是裁判依据",
        "",
    ]
    for q in page["questions"]:
        head += [f"## 第{b['batch']}批·问题{q['no']}：{q['title']}", ""]
        for line in q["body"]:
            head += [line, ""]
    return "\n".join(head)


def store(b, page, meta):
    """写入一批语料；返回问题说明，空串表示与基准一致。"""
    text = render_batch(b, page)
    write(corpus_file(b["batch"]), text)
    problems = []
    if page["sha256"] != b["text_sha256"]:
        problems.append("正文与基准指纹不同")
    if [squeeze(q["title"]) for q in page["questions"]] != [squeeze(q) for q in b["questions"]]:
        problems.append("题目与索引不同")
    if page["date"] and page["date"] != b["date"]:
        problems.append(f"发布日期不同（页面 {page['date']}）")
    meta[str(b["batch"])] = {"file_sha256": sha(text), "matches_baseline": not problems,
                             "collected": time.strftime("%Y-%m-%d")}
    write(META, json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    return "；".join(problems)


def intact(b, meta):
    f, rec = corpus_file(b["batch"]), meta.get(str(b["batch"]))
    return bool(rec and rec["matches_baseline"] and f.exists()
                and hashlib.sha256(f.read_bytes()).hexdigest() == rec["file_sha256"])


def cmd_collect(args):
    m, meta, failed = load_manifest(), load_meta(), 0
    done = 0
    for b in m["batches"]:
        if intact(b, meta) and not args.force:
            done += 1
            continue
        try:
            if args.from_dir:
                src = Path(args.from_dir) / f"{b['id']}.html"
                if not src.exists():
                    raise RuntimeError(f"缺少 {src.name}（{page_url(b['id'])}）")
                html = src.read_text(encoding="utf-8")
            else:
                html = fetch(page_url(b["id"]))
                time.sleep(args.delay)
            problem = store(b, parse_page(html), meta)
        except (RuntimeError, ValueError, UnicodeDecodeError) as e:
            problem = f"未采集：{e}"
        if problem:
            failed += 1
            print(f"第{b['batch']}批  需处理：{problem}")
        else:
            done += 1
            print(f"第{b['batch']}批  一致，{len(b['questions'])} 题")
    print(f"完成 {done}/{len(m['batches'])} 批，需处理 {failed} 批。")
    return 1 if failed else 0


def cmd_update(args):
    m, meta = load_manifest(), load_meta()
    known = {b["id"] for b in m["batches"]}
    numbers = {b["batch"] for b in m["batches"]}
    q = urllib.parse.quote("法答网精选答问")
    html = fetch(f"{SITE}/search.html?content={q}&page=1")
    found = {}
    for aid, inner in re.findall(r'<a[^>]+href="[^"]*/xiangqing/(\d+)\.html"[^>]*>(.*?)</a>', html, re.S):
        title = squeeze(re.sub(r"<[^>]+>", "", inner))
        hit = re.match(r"法答网精选答问[（(]第(.+?)批[）)](?:[—-]+(.+))?$", title)
        if hit:
            found[aid] = (cn_number(hit.group(1)), hit.group(2) or "")
    if not found:
        print("检索页没有返回任何批次，可能是官网改版或访问受限，请人工查看。")
        return 1
    new = sorted((n, aid, topic) for aid, (n, topic) in found.items() if aid not in known)
    if not new:
        print(f"没有新批次（官网最新为第{max(n for n, _ in found.values())}批）。")
        return 0
    failed = 0
    for n, aid, topic in new:
        try:
            if n in numbers:
                raise ValueError("该批次已在索引中，但官网编号不同，请人工核对是否重新发布")
            page = parse_page(fetch(page_url(aid)))
            if not page["date"]:
                raise ValueError("页面没有发布日期")
        except (RuntimeError, ValueError) as e:
            failed += 1
            print(f"第{n}批  未加入：{e}（{page_url(aid)}）")
            continue
        b = {"batch": n, "id": aid, "topic": topic, "date": page["date"], "text_sha256": page["sha256"],
             "baseline": time.strftime("%Y-%m-%d") + " 脚本采集，待人工对照官网",
             "questions": [x["title"] for x in page["questions"]]}
        m["batches"].append(b)
        if n in m["missing"]:
            m["missing"].remove(n)
        store(b, page, meta)
        save_manifest(m)
        print(f"第{n}批  已加入，{len(b['questions'])} 题。请打开官网对照：{page_url(aid)}")
    build_index(m)
    return 1 if failed else 0


def cmd_verify(_):
    m, meta = load_manifest(), load_meta()
    if not meta:
        print("尚未采集语料。运行：python scripts/fadawang.py collect")
        return 1
    bad = [b["batch"] for b in m["batches"] if not intact(b, meta)]
    print(f"{len(m['batches']) - len(bad)}/{len(m['batches'])} 批完好。" + (f"缺失、被改动或与基准不同：{bad}" if bad else ""))
    return 1 if bad else 0


# ---------- 检索 ----------

def sections():
    """逐题产出 (批, 题号, 题目, 正文, 是否有正文)。没有语料的批次只有题目。"""
    m, meta = load_manifest(), load_meta()
    for b in m["batches"]:
        bodies = {}
        if intact(b, meta):
            text = corpus_file(b["batch"]).read_text(encoding="utf-8")
            for part in re.split(r"(?m)^## (?=第\d+批·问题)", text)[1:]:
                head, body = part.split("\n", 1)
                bodies[int(re.search(r"问题(\d+)", head).group(1))] = body.strip()
        for no, title in enumerate(b["questions"], 1):
            yield b, no, title, bodies.get(no, ""), no in bodies


def cmd_search(args):
    hits, no_body = [], 0
    for b, no, title, body, has_body in sections():
        no_body += not has_body
        in_title = [w in title for w in args.words]
        in_all = [w in title or w in body for w in args.words]
        if (any if args.any else all)(in_all):
            hits.append((-sum(in_title), -sum(in_all), -b["batch"], no, b, title, body))
    hits.sort(key=lambda h: h[:4])
    for *_, no, b, title, body in hits[: args.limit]:
        print(f"第{b['batch']}批·问题{no}  {b['date']}  {title}\n  {page_url(b['id'])}")
        for w in args.words:
            i = body.find(w)
            if i >= 0 and w not in title:
                print("  正文：…" + body[max(0, i - 30): i + 50].replace("\n", " ") + "…")
    print(f"命中 {len(hits)} 题" + (f"，显示前 {args.limit} 题" if len(hits) > args.limit else "") + "。")
    if no_body:
        print(f"注意：有 {no_body} 题没有可用的本地语料，只检索了题目，未检索正文。")
    return 0


def cmd_show(args):
    m = re.fullmatch(r"(\d+)-(\d+)", args.ref)
    if not m:
        print("格式：批次-题号，例如 37-1")
        return 2
    for b, no, title, body, has_body in sections():
        if (b["batch"], no) == (int(m.group(1)), int(m.group(2))):
            print(f"第{b['batch']}批·问题{no}（人民法院报，{b['date']}）\n{page_url(b['id'])}\n\n{title}\n")
            print(body if has_body else "没有可用的本地语料，请打开上面的官网页面阅读原文。")
            return 0
    print("没有这一题。")
    return 1


def build_index(m):
    n = sum(len(b["questions"]) for b in m["batches"])
    out = ["# 题目索引", "",
           f"共 {len(m['batches'])} 批 {n} 题。由 `scripts/fadawang.py index` 生成，不要手工修改。题目为官网原文，不含答疑意见。", "",
           f"官网未见的批次：{'、'.join(f'第{x}批' for x in m['missing']) or '无'}，未收录。", ""]
    for b in reversed(m["batches"]):
        out += [f"## 第{b['batch']}批" + (f" {b['topic']}" if b["topic"] else " 综合") + f"（{b['date']}）", "", page_url(b["id"]), ""]
        out += [f"- {b['batch']}-{i} {q}" for i, q in enumerate(b["questions"], 1)] + [""]
    write(INDEX, "\n".join(out))
    print(f"题目索引已生成：{len(m['batches'])} 批 {n} 题。")


def cmd_index(_):
    build_index(load_manifest())
    return 0


def cmd_pack(args):
    out = Path(args.output).resolve()
    files = [f for f in sorted(ROOT.rglob("*")) if f.is_file() and "__pycache__" not in f.parts and f.resolve() != out]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, Path("fadawang-qa") / f.relative_to(ROOT))
    print(f"已打包 {len(files)} 个文件：{out}")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("collect"); p.add_argument("--from-dir"); p.add_argument("--force", action="store_true")
    p.add_argument("--delay", type=float, default=1.0); p.set_defaults(run=cmd_collect)
    sub.add_parser("update").set_defaults(run=cmd_update)
    sub.add_parser("verify").set_defaults(run=cmd_verify)
    p = sub.add_parser("search"); p.add_argument("words", nargs="+"); p.add_argument("--any", action="store_true")
    p.add_argument("--limit", type=int, default=15); p.set_defaults(run=cmd_search)
    p = sub.add_parser("show"); p.add_argument("ref"); p.set_defaults(run=cmd_show)
    sub.add_parser("index").set_defaults(run=cmd_index)
    p = sub.add_parser("pack"); p.add_argument("output"); p.set_defaults(run=cmd_pack)
    args = ap.parse_args(argv)
    try:
        return args.run(args)
    except RuntimeError as e:
        print(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
