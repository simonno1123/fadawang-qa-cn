# fadawang-qa-cn：法答网精选答问检索

检索最高人民法院《法答网精选答问》并准确引用，作为法条、司法解释和案例之外的参考。独立项目，可单独使用，也可供其他法律技能引用。

答疑意见仅供学习、研究和参考，不是裁判依据。

## 收录范围

最高人民法院官网公开发布的各批次，当前收录到哪一批见[题目索引](skills/fadawang-qa/references/01-question-index.md)。第 18、27 批在官网没有找到，未收录。法答网内部的其他答疑不公开，不在范围内。

仓库附带题目、日期、官网链接和每批正文的 SHA-256 指纹，**不附带答疑正文**。正文由使用者从官网采集到本机。

## 开始使用

需要 Python 3.9 以上，不需要安装其他包。在 `skills/fadawang-qa/` 目录下运行：

```text
python scripts/fadawang.py collect          采集全部语料并与基准指纹比对
python scripts/fadawang.py search 追加 股东   检索
python scripts/fadawang.py show 37-3        查看全文
python scripts/fadawang.py update           查找并加入新批次
python scripts/fadawang.py verify           校验语料
python scripts/fadawang.py pack ../../fadawang-qa.skill   连同语料打包
```

- 不采集也能用：按题目索引定位，再打开官网阅读，但检索不到只出现在正文里的内容。
- 官网拒绝脚本访问时：用浏览器把页面另存为 `<编号>.html`（UTF-8，仅 HTML），放进一个文件夹，运行 `collect --from-dir 文件夹`。
- 提示"与基准指纹不同"时：可能是官网修订了文字，也可能是采集出错。该批在处理前不会用于检索。确认是官网修订后，再更新 `data/batches.json` 中的指纹。

安装方式：

- **Claude Code 插件**：仓库发布后，`/plugin marketplace add simonno1123/fadawang-qa-cn`，再安装 `fadawang-qa-cn`。
- **claude.ai 技能**：上传 `pack` 生成的文件。

## 结构

```text
skills/fadawang-qa/
  SKILL.md                          检索流程、引用格式、强制规则
  data/batches.json                 批次清单与指纹（事实源）
  references/01-question-index.md   题目索引（由脚本生成）
  references/corpus/                本机采集的语料（不提交）
  scripts/fadawang.py               采集、更新、校验、检索、打包
tests/test_fadawang.py              自动测试
```

## 测试

`python -m unittest discover -s tests`

## 许可

代码与文档采用 Apache-2.0，不涵盖从官网采集的内容。第 1 至 3 批含学者点评，公开发布语料前应先确认权利状况。
