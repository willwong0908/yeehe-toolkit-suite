"""Opt-in, resumable paid comparison using only the synthetic workbook generated below."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dsh" / "preprocess"))
import backend
import term_review

SCOPE = "只收录游戏世界中有专名的道具和地点。分类只用「道具」或「地点」。排除数量、变量、普通物品、动作、按钮指令与系统功能。"
MODEL = "deepseek-flash"


def fixture():
    data = []
    for item, place in zip(("星钥匙","琥珀罗盘","潮声铃","月纹石","银羽徽章","镜潮锚","赤焰结晶","夜航灯"),
                           ("霜月之门","落星港","翡翠回廊","月眠谷","银砂城","镜海码头","赤霞洞窟","夜幕灯塔")):
        both = {item:"道具", place:"地点"}
        data.extend([
            (f"使用道具{item}，即可传送到{place}。", "系统说明", both),
            (f"前往{place}，寻找当地的商人。", "任务目标", {place:"地点"}),
            (f"获得{item}后，可在背包中查看这件道具。", "任务奖励", {item:"道具"}),
            (f"点击确认以追踪目的地：{place}。", "地图提示", {place:"地点"}),
            (f"拾取散落在{place}的{item}。", "任务目标", both),
            (f"打开第{len(data)+1}页后，可以调整界面字号。", "界面说明", {}),
            (f"奖励预览：普通木材 × {len(data)+2}。", "界面说明", {}),
            (f"{place}的地图已解锁。", "地图提示", {place:"地点"}),
        ])
    data += [("失物招领簿记着一件遗失的道具，名为薄暮铃。", "剧情对白", {"薄暮铃":"道具"}),
             ("获得暮羽罗盘后，便可将这件道具交给向导。", "任务奖励", {"暮羽罗盘":"道具"}),
             ("捧起那件名为青璃印的信物，小心放回盒中。", "剧情对白", {"青璃印":"道具"})]
    # Errors are specified before sampling; neither mode sees the gold or planted list.
    baseline = [dict(gold) for _, _, gold in data]
    del baseline[0]["霜月之门"]               # second term missed
    baseline[10].clear()                      # completely missed row, known term elsewhere
    baseline[64].clear()                      # completely missed row, unique context
    baseline[65].clear()                      # completely missed row, same reward template
    baseline[66].clear()                      # another isolated context
    baseline[3]["点击"] = "道具"              # spurious UI action mixed with a valid term
    baseline[21]["打开"] = "道具"             # spurious-only row
    baseline[42]["镜潮锚"] = "地点"           # misclassification
    for index in (0, 3, 10):                 # exact duplicate rows must inherit corrections
        data.append(data[index])
        baseline.append(dict(baseline[index]))
    return data, baseline


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def run(folder, live, scenario="small"):
    from qa_preprocess_large_fixture import fixture as large_fixture
    folder.mkdir(parents=True, exist_ok=True)
    work = folder / "模拟项目"
    work.mkdir(exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(folder / "state")
    path = work / "游戏术语模拟.xlsx"
    data, baseline = large_fixture() if scenario == "large" else fixture()
    if scenario == "amber":
        data, baseline = data[8:16], baseline[8:16]
    digest = lambda obj: hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode()).hexdigest()
    manifest = {"scenario":scenario, "dataset":digest([data, baseline]), "prompt":digest(term_review.PROMPT),
                "model":MODEL, "scope":SCOPE}
    manifest_path = folder/"运行配置.json"
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        raise ValueError("复核配置或样本与已有运行不一致，请使用新的输出目录")
    if path.exists() and not manifest_path.exists():
        raise ValueError("已有工作簿缺少运行配置，请使用新的输出目录")
    write_json(manifest_path, manifest)
    if not path.exists():
        book = Workbook()
        sheet = book.active
        sheet.title = "本地化文本"
        sheet.append(["ID","原文","类型"])
        for n, (source, context, _) in enumerate(data, 1):
            sheet.append([n, source, context])
        book.save(path)
        book.close()
    source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    records = [{"row":i,"text":d[0],"context":d[1],"initial":base,"gold":d[2]} for i,(d,base) in enumerate(zip(data,baseline),2)]
    comparison = {"fileSha256":source_hash,"initialSha256":hashlib.sha256(json.dumps(baseline,ensure_ascii=False).encode()).hexdigest(),
                  "model":MODEL,"scope":SCOPE,"results":{}}
    write_json(folder / "模拟初提与标准答案.json",records)
    modes = (("full","全量"),) if scenario == "amber" else (("focused","重点"), ("full","全量"))
    for mode, label in modes:
        def call(op, **args):
            return backend.dispatch({"op":op,"workspace":str(work),"sessionId":mode,**args})
        task = call("status")
        if task["status"] == "empty":
            task = call("preview", file=path.name)
        args = {"taskId":task["taskId"]}
        if task["status"] == "preview":
            task = call("confirm", **args, scope=SCOPE, reviewMode=mode)
        if task["status"] == "confirmed":
            while task["offset"] < task["total"]:
                pg = call("batch", **args, limit=50)
                terms = [{"row":row["row"],"term":term,"category":cat} for row in pg["rows"]
                         for term, cat in baseline[row["row"]-2].items()]
                task = call("commit", **args, offset=pg["offset"], terms=terms)
            task = call("finish", **args)
        if not live:
            print(mode, "queued",task["review"]["planned"],"of",task["review"]["total"])
            continue
        send = term_review.model_call
        def measured(identity, scope, rows, feedback=""):
            result = send(identity, scope, rows, feedback)
            record = {"mode":mode, "model":result.get("model"), "ids":[r["id"] for r in rows],
                      "usage":result.get("usage"), "reply":result["choices"][0]["message"].get("content")}
            with (folder/"调用记录.jsonl").open("a",encoding="utf-8") as f:
                f.write(json.dumps(record,ensure_ascii=False)+"\n")
            return result
        term_review.model_call = measured
        while task["status"] == "reviewing":
            try:
                task = call("review_step", **args, cursor=task["review"]["checked"],
                            _identity={"key":os.environ["DEEPSEEK_API_KEY"],"model":MODEL})
            except ValueError as exc:
                task = call("status", **args)
                print(str(exc), flush=True)
                if "lastValidationError" not in task["review"] or task["review"].get("retriesHere",0) >= 3:
                    raise
                continue
            print(mode,task["status"],task["review"]["checked"],task["review"]["planned"],
                  task["review"]["totalTokens"],flush=True)
        term_review.model_call = send
        outfile = folder / (label+"复核.xlsx")
        shutil.copyfile(work/task["outputFile"],outfile)
        with closing(load_workbook(outfile, read_only=True)) as result:
            actual = {i:{} for i in range(2,len(data)+2)}
            for term, cat, _, _, _, row, *_ in list(result["来源"].values)[1:]:
                actual[row][term] = cat
            changes = [dict(zip(("row","action","term","before","after","reason","source"),row))
                       for row in list(result["复核变更"].values)[1:]]
        residual = [{"row":i,"expected":gold,"actual":actual[i]} for i,(_,_,gold) in enumerate(data,2) if actual[i]!=gold]
        comparison["results"][mode] = {"review":task["review"],"changes":changes,"remaining":residual}
        write_json(folder / "实测对比.json",comparison)
        print(label,Counter(c["action"] for c in changes), "remaining",len(residual),flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--run-dir",type=Path,required=True)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--scenario",choices=("small","large","amber"),default="small")
    args=parser.parse_args()
    run(args.run_dir.resolve(),args.live,args.scenario)
