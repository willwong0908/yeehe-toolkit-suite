"""Exercise DSH Tag extraction on synthetic source text and score the exported regex order."""
import argparse
from collections import Counter
from contextlib import closing
import csv
import io
import json
import os
from pathlib import Path
import re
import sys
import time

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dsh" / "preprocess"))
import backend
from term_extractor_app.models import NonTransRegexRow
from term_extractor_app.nontrans import protect_nontrans_text

# Markup in the answer key is stripped before writing the input file.
SAMPLE = [
    ("占位符", "«{player}»获得了«{0}»枚金币。"),
    ("占位符", "从«{0}»/«{1}»升级至«{2}»。"),
    ("占位符", "获得«#{ITEM_ID}»，交给«${owner}»。"),
    ("占位符", "预计耗时 «{0:F2}» 秒，倍率 «{bonus_pct}»。"),
    ("占位符", "«$player» 对 «@target» 说：请稍等。"),
    ("printf", "胜场：«%d»，胜率：«%.1f»«%%»。"),
    ("printf", "«%1$s» 持有 «%2$04d» 枚碎片。"),
    ("printf", "序号 «%02d»，显示名 «%s»。"),
    ("富文本", "«<b>»获得«<i>»新奖励«</i>»！«</b>»"),
    ("富文本", '«<color=#FF9900>»稀有«</color>» «<sprite name="gem_01">»'),
    ("富文本", '前往«<link="quest.1">»任务说明«</link>»。'),
    ("富文本", '第一行«<br/>»第二行«<br />»第三行。'),
    ("富文本", '点击«<img src="coin.png" alt="coin" />»领取。'),
    ("实体和转义", r'第一行«\n»第二行«\t»«{name}»。'),
    ("实体和转义", "盐 «&amp;» 胡椒；长度 «&lt;» 上限。"),
    ("实体和转义", "手柄图标 «&#9733;» «&#x2605;»。"),
    ("方括号", "«[b]»已连接«[/b]»，按«[key:Jump]»继续。"),
    ("方括号", "背包中有«[icon:coin]»«{count}»个代币。"),
    ("复合标记", "过场指令 «[[cue:shop.open]]»，返回时触发 «[[cue:shop.close]]»。"),
    ("复合标记", "夜间进入大厅时调用 «[[cue:lobby.night]]»。"),
    ("复合标记", "«<b>»«[icon:gem]»«${amount}»«</b>»"),
    ("重复", r"«{0}»«{0}»«\n»«{0}»"),
    ("普通正文", "生命低于 50% 时，攻击力增加 10%。"),
    ("普通正文", "只有当 2 < 5 且 8 > 3 时，挑战才算完成。"),
    ("普通正文", "版本 v1.3.0 需要 8 GB，售价 $12.50。"),
    ("普通正文", "如有问题，请写信到 support@example.test。"),
    ("普通正文", "攻略原文仅说 [请稍等]，这三个字仍要翻译。"),
    ("普通正文", "文案标题为 [Chapter One]，标题本身需要翻译。"),
    ("普通正文", "用普通文本说明：A & B，1/2 与 2:1。"),
    ("普通正文", "按下按钮后，返回大厅。"),
    ("混合", "你有 «{count}» 张券；额外加成 20%，请查看邮件。"),
    ("混合", r'«<b>»请稍等«</b>»«\n»联系客服 help@game.test。'),
]
HOLDOUT = [
    ("占位符", "当前区域 «#{ZONE_ID}»，队长 «${leader}»。"),
    ("占位符", "消耗 «{qty}»，效果持续 «{0:F3}» 秒。"),
    ("printf", "姓名 «%3$s»，得分 «%1$06d»，占比 «%.2f»«%%»。"),
    ("富文本", '«<color=#00CCFF>»冰«</color>»«<sprite name="ice_2">»'),
    ("复合标记", "演出开始 «[[cue:arena.start]]»，转场 «[[cue:arena.end]]»。"),
    ("实体和转义", r'«&amp;»«&#x2665;»«\n»完成。'),
    ("方括号", "«[icon:shield]» 抵挡 «{0}» 点伤害。"),
    ("普通正文", "进度 75%，售价 $99.90，版本 v2.1。"),
    ("普通正文", "请联系 qa@studio.test 反馈。"),
    ("普通正文", "翻译 [Read Me] 中的两个词，并保持原意。"),
    ("普通正文", "比较 1 < 4、5 > 2 的大小。"),
]


# Targeted probes follow the blind holdout and use only the already exported patterns.
BOUNDARIES = [
    ("英文折扣", "Get 50% off your first purchase."),
    ("英文百分比", "Your party is 100% ready."),
    ("英文百分比", "Gain 15% more experience for 30 seconds."),
    ("数学", "The score must be > 3 and < 10."),
    ("正文方括号", "Translate the button label [Save] into French."),
    ("正文方括号", "Translate the heading [Load Game] into French."),
    ("换行与占位符", r'New high score: «%1$d»!«\n»Welcome back, «${player}».'),
    ("嵌套与重复", "«<b>»«<i>»«{0}»«</i>»«</b>»«{0}»"),
    ("带引号属性", 'Open «<link title="A > B">»compare«</link>».'),
    ("普通价格", "This item costs $19.99 or 500 coins."),
]


def decode(annotated):
    text, spans = "", []
    end = 0
    for match in re.finditer("«([^«»]+)»", annotated):
        text += annotated[end:match.start()]
        value = match.group(1)
        spans.append((len(text),len(text)+len(value),value))
        text += value
        end = match.end()
    return text + annotated[end:], spans


def write_input(folder):
    project = folder / "模拟项目"
    project.mkdir(parents=True,exist_ok=True)
    path = project / "游戏文本.csv"
    buffer = io.StringIO(newline="")
    w = csv.writer(buffer)
    w.writerow(["ID","原文","译文"])
    for i, (_, annotated) in enumerate(SAMPLE,1):
        w.writerow([i,decode(annotated)[0],"仅作未选列对照 ZX_unused_column"])
    encoded = buffer.getvalue().encode("utf-8-sig")
    if not path.exists():
        path.write_bytes(encoded)
    elif path.read_bytes() != encoded:
        raise ValueError("该目录已有另一份模拟输入，请换一个运行目录")
    return path


def score(cases, patterns):
    counts = Counter()
    details = []
    for n, (family, annotated) in enumerate(cases,2):
        text, expected = decode(annotated)
        matches = protect_nontrans_text(text,patterns).matches
        actual = [(m.start,m.end,m.text) for m in matches]
        good = sorted(set(actual) & set(expected))
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        counts.update(correct=len(good),expected=len(expected),miss=len(missing),extra=len(extra),
                      rows=1,exact=int(not missing and not extra))
        details.append(dict(row=n,family=family,text=text,expected=expected,matched=actual,miss=missing,
                            extra=[dict(span=e,rule=next(m.row_id for m in matches if (m.start,m.end,m.text)==e)) for e in extra]))
    return dict(counts=counts,rows=details)


def run(folder, live):
    folder.mkdir(parents=True,exist_ok=True)
    path = write_input(folder)
    os.environ["LOCALAPPDATA"] = str(folder/"state")
    os.environ["APPDATA"] = str(folder/"roaming")
    def call(op,**args):
        return backend.dispatch(dict(op=op,workspace=str(path.parent),sessionId="Tag提取验收",**args))
    task = call("classic_status")
    if task["status"] == "empty" and not live:
        print("本地样本已生成",len(SAMPLE),len(HOLDOUT))
        return
    if task["status"] == "empty":
        task = call("classic_start",path=path.name,mode="nontrans",headers=["原文"],language="简体中文",
                    _identity={"key":os.environ["DEEPSEEK_API_KEY"],"model":"deepseek-flash"})
    while task["status"] == "running":
        time.sleep(1)
        task = call("classic_status",job=task["job"])
    if task["status"] != "finished":
        raise RuntimeError(task.get("message") or task["status"])
    output = path.parent / task["outputFile"]
    with closing(load_workbook(output, read_only=True)) as book:
        values = list(book.active.values)
        assert values[0][:2] == ("排序","正则表达式"), values[0]
        patterns = []
        for index, line in enumerate(values[1:],1):
            order, pattern = line[:2]
            assert order == index and re.compile(pattern)
            patterns.append(NonTransRegexRow(str(index),str(index),"",pattern,"single",str(line[-2]),index))
    result = {"output":task["outputFile"],"rules":len(patterns),"learned":task.get("learned"),
              "input":score(SAMPLE,patterns),"holdout":score(HOLDOUT,patterns),
              "boundaries":score(BOUNDARIES,patterns)}
    receipts = [json.loads(p.read_text(encoding="utf8")) for p in (folder/"state").rglob("response_*.json")]
    result["api"] = {"responses":len(receipts), "stages":dict(Counter(r["task_type"] for r in receipts)),
                     "tokens":sum(r["response_metadata"]["usage"]["total_tokens"] for r in receipts)}
    with (folder/"匹配差异.csv").open("w",encoding="utf-8-sig",newline="") as report:
        writer = csv.writer(report)
        writer.writerow(["测试组","行号","原文","未完整保护","额外保护","命中的规则序号"])
        for group, label in (("input","提取原文"),("holdout","独立验证"),("boundaries","专项边界")):
            for row in result[group]["rows"]:
                if row["miss"] or row["extra"]:
                    writer.writerow([label,row["row"],row["text"],"、".join(e[2] for e in row["miss"]),
                                     "、".join(e["span"][2] for e in row["extra"]),"、".join(e["rule"] for e in row["extra"])])
    (folder/"逐行核对.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf8")
    print(json.dumps({**{k:result[k] for k in ("output","rules","learned")},
                      **{group:result[group]["counts"] for group in ("input","holdout","boundaries")}},ensure_ascii=False))


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--run-dir",required=True,type=Path)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    run(args.run_dir.resolve(),args.live)
