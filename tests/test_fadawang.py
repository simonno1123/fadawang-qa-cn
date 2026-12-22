import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "fadawang-qa"

# 两种版式：<br> 分行（近期批次）与 <p> 分段（早期批次）。内容为虚构。
PAGE_BR = """<html><body><div class="t">发布时间：2030-01-02 08:00:00</div>
<div class="txt_txt" id="zoom">　　<span>法答网是……平台。<br>
　　<strong>问题1：甲能否追加乙？</strong><br>
　　答疑意见：不能&ldquo;直接&rdquo;追加。<br>
　　另行诉讼。<br/>
　　咨询人：某法院&nbsp; 张&nbsp; 三<br>
　　<strong>问题 2：<b>丙</b>如何处理？</strong><br>
　　答疑意见：<br>　　依法处理。</span></div><div>问题3：页脚不应收录</div></body></html>"""
PAGE_P = """<div id="zoom"><div><p>开栏的话：</p></div><p><strong>问题1：甲能否追加乙？</strong></p>
<p>答疑意见：不能“直接”追加。</p></div><p>发布时间：2030-01-02 08:00</p>"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "fadawang-qa"
        shutil.copytree(SKILL, root, ignore=shutil.ignore_patterns("corpus", "__pycache__"))
        spec = importlib.util.spec_from_file_location("fw", root / "scripts" / "fadawang.py")
        self.fw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fw)
        self.fw.time.sleep = lambda *_: None
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_cmd(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.fw.main(list(argv))
        return code, buf.getvalue()

    def use_fake_batch(self, page=PAGE_BR):
        p = self.fw.parse_page(page)
        self.fw.save_manifest({"missing": [], "batches": [{
            "batch": 1, "id": "100", "topic": "", "date": "2030-01-02", "text_sha256": p["sha256"],
            "baseline": "测试", "questions": [q["title"] for q in p["questions"]]}]})


class Parse(Base):
    def test_br_layout(self):
        p = self.fw.parse_page(PAGE_BR)
        self.assertEqual([q["title"] for q in p["questions"]], ["甲能否追加乙？", "丙如何处理？"])
        self.assertEqual(p["questions"][0]["body"], ["答疑意见：不能“直接”追加。", "另行诉讼。", "咨询人：某法院 张 三"])
        self.assertEqual(p["date"], "2030-01-02")

    def test_p_layout_and_preamble_dropped(self):
        p = self.fw.parse_page(PAGE_P)
        self.assertEqual(p["questions"][0]["body"], ["答疑意见：不能“直接”追加。"])

    def test_rejects_bad_pages(self):
        for bad in ("<html>拒绝访问</html>", '<div id="zoom"></div>',
                    '<div id="zoom">问题1：a<br>x<br>问题3：b<br>y</div>', '<div id="zoom">问题1：a<br>问题2：b<br>y</div>'):
            with self.assertRaises(ValueError):
                self.fw.parse_page(bad)

    def test_cn_number(self):
        for s, n in {"一": 1, "十": 10, "十八": 18, "二十": 20, "四十一": 41, "一百零二": 102, "42": 42}.items():
            self.assertEqual(self.fw.cn_number(s), n)


class Manifest(Base):
    def test_real_manifest(self):
        m = self.fw.load_manifest()
        nums = [b["batch"] for b in m["batches"]]
        self.assertEqual(len(nums), len(set(nums)))
        self.assertEqual(sorted(nums + m["missing"]), list(range(1, max(nums) + 1)))
        for b in m["batches"]:
            self.assertRegex(b["text_sha256"], r"^[0-9a-f]{64}$")

    def test_index_is_current(self):
        before = self.fw.INDEX.read_bytes()
        self.run_cmd("index")
        self.assertEqual(before, self.fw.INDEX.read_bytes())


class Flow(Base):
    def test_collect_search_show_verify(self):
        self.use_fake_batch()
        self.fw.fetch = lambda url: PAGE_BR
        self.assertEqual(self.run_cmd("collect")[0], 0)
        self.assertEqual(self.run_cmd("verify")[0], 0)
        out = self.run_cmd("search", "另行诉讼")[1]   # 只出现在正文
        self.assertIn("命中 1 题", out)
        self.assertNotIn("只检索了题目", out)
        self.assertIn("另行诉讼", self.run_cmd("show", "1-1")[1])
        f = self.fw.corpus_file(1)                      # 被改动的语料不得使用
        f.write_bytes(f.read_bytes().replace("不能".encode(), "可以".encode()))
        self.assertEqual(self.run_cmd("verify")[0], 1)
        self.assertNotIn("可以", self.run_cmd("show", "1-1")[1])

    def test_mismatch_not_used(self):
        self.use_fake_batch()
        self.fw.fetch = lambda url: PAGE_BR.replace("另行诉讼", "不得诉讼")
        code, out = self.run_cmd("collect")
        self.assertEqual(code, 1)
        self.assertIn("指纹不同", out)
        self.assertNotIn("不得诉讼", self.run_cmd("show", "1-1")[1])

    def test_from_dir(self):
        self.use_fake_batch()
        self.assertEqual(self.run_cmd("collect", "--from-dir", str(self.tmp))[0], 1)
        (self.tmp / "100.html").write_text(PAGE_BR, encoding="utf-8")
        self.assertEqual(self.run_cmd("collect", "--from-dir", str(self.tmp))[0], 0)

    def test_title_only_search_warns(self):
        out = self.run_cmd("search", "追加", "被执行人")[1]
        self.assertIn("第37批·问题3", out)
        self.assertIn("只检索了题目", out)

    def test_update(self):
        self.use_fake_batch()
        listing = ('<a class="x" href="/zixun/xiangqing/100.html">法答网精选答问（第一批）</a>'
                   '<a href="/zixun/xiangqing/200.html"><b>法答网精选答问</b>（第二批）\n——执行专题</a>')
        self.fw.fetch = lambda url: listing if "search" in url else PAGE_BR
        self.assertEqual(self.run_cmd("update")[0], 0)
        b = self.fw.load_manifest()["batches"][-1]
        self.assertEqual((b["batch"], b["id"], b["topic"]), (2, "200", "执行专题"))
        self.assertIn("待人工", b["baseline"])
        self.assertIn("没有新批次", self.run_cmd("update")[1])
        self.fw.fetch = lambda url: "<html></html>"
        self.assertEqual(self.run_cmd("update")[0], 1)


if __name__ == "__main__":
    unittest.main()
