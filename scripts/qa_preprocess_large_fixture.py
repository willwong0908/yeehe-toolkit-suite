"""Synthetic paired benchmark. The random seeds and planted errors precede review selection."""
from random import Random


def fixture():
    prefixes = "青砂 雾岚 绀月 赤槐 翠汐 绯云 苍梧 霜羽 暮纹 玄潮".split()
    relics = "灯盏 玉扣 风铃 铜镜 纹章 玉笛 笔洗 罗盘".split()
    sites = "渡口 隘口 山庄 深井 石窟 坞堡 书院 栈桥".split()
    seals = "星盘 翎扇 墨砚 玉匣 砂漏 符节 羽冠 骨笛".split()
    ruins = "旧驿 苗圃 哨所 听雨台 盐场 塔楼 石坊 渔港".split()
    lines, initial = [], []
    random = Random(46202)
    # Independent of sampler, row order and hash priorities. Each error is unique by source/context.
    faults = {slot: set(random.sample(range(80), count)) for slot, count in
              ((0, 6), (1, 5), (2, 4), (3, 4), (4, 5), (5, 8), (6, 8), (7, 3))}
    for kit in range(80):
        prefix, suffix = divmod(kit, 8)
        item = prefixes[prefix] + relics[suffix]
        place = prefixes[(prefix+3)%10] + sites[suffix]
        single_item = prefixes[(prefix+5)%10] + seals[suffix]
        single_place = prefixes[(prefix+7)%10] + ruins[suffix]
        chapter = kit+1
        slots = [
            (f"携带{item}，到{place}找渡船人交接。", "委托目标", {item:"道具",place:"地点"}),
            (f"在{place}拾取失落的{item}。", "任务追踪", {place:"地点",item:"道具"}),
            (f"{item}的铭文已经修复，这件信物将归还给你。", "道具交付", {item:"道具"}),
            (f"点击定位，查看{place}附近的委托。", "地图操作", {place:"地点"}),
            (f"在第{chapter}份清单上勾选确认，再关闭面板。", "通用指引", {}),
            (f"“{single_item}”？是师父给那件藏品起的名字，我只见过一次。", "藏品对白", {single_item:"道具"}),
            (f"{single_place}是旧地图上的地名，渡船人说那里早已无人居住。", "旅行手记", {single_place:"地点"}),
            (f"《巡游记》第{chapter}页说明：拖动滑块调整音量。", "系统教程（书名不在收录范围）", {}),
            (f"到达{place}之后，先在街边等候联络。", "章节目标", {place:"地点"}),
            (f"报酬为普通布料 × {chapter}；在清单上签收即可。", "结算提示", {}),
        ]
        for slot, (text, context, gold) in enumerate(slots):
            base = dict(gold)
            if kit in faults.get(slot, ()):
                if slot == 0:
                    del base[place]
                elif slot == 1:
                    del base[item]
                elif slot == 2:
                    base[item] = "地点"
                elif slot == 3:
                    base["点击定位"] = "道具"
                elif slot == 4:
                    base["确认"] = "道具"
                elif slot in (5, 6):
                    base.clear()
                elif slot == 7:
                    base["调整音量"] = "道具"
            lines.append((text, context, gold))
            initial.append(base)
    indices = list(range(len(lines)))
    indices += random.sample(indices, 240)
    random.shuffle(indices)
    return [lines[i] for i in indices], [initial[i].copy() for i in indices]
