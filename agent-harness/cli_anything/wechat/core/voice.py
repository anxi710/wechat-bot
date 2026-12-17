"""Local chat lines with a private, persistent rotation of template numbers."""
import json
from random import SystemRandom

from .harness import PROVIDER
from .identity import BOT_NAME, HEADER
from .memory import atomic_write, local_time
from .request import now

HELP_TEXT = (f"「{HEADER}」@{BOT_NAME} /ask <问题> 待机单问｜@{BOT_NAME} /chat 连聊 5 分钟｜/ask <问题> 或直接问续时｜"
             f"/stop 结束｜@{BOT_NAME} /status 状态｜@{BOT_NAME} /help 帮助。支持引用、1–9 张图。"
             f"待机仍记录，{PROVIDER} 处理，公开搜索词可发 Exa。")

OPENINGS = (
    "我从奥林匹斯偷了五分钟。/ask 问点能让诸神{challenge}的。每问一次，我再偷五分钟。",
    "刚路过，听见有人念我全名。直接问吧，谁又跟谁打赌了？",
    "等一下，翅膀卡门上了。好了，直接问，瓜从哪儿开始吃？",
    "群里刚刚是不是有人说「这玩意儿我就不信有人懂」？/ask，让我试试。",
    "您呼叫的神正在摸鱼，现已被鱼举报。/ask，给我找点正事干。",
    "放大镜和瓜子都带了。直接问吧，今天用哪个？",
    "你们负责提出离谱的假设，我负责看看它到底有多离谱。/ask 开整。",
    "谁手里有一长串截图不想看？丢过来，/ask 一声，我替你读。",
    "先说好，接梗可以，背锅得加钱。直接问，什么事？",
    "本群临时外援抵达。/ask 把题发来，我先看看要不要喊场外援助。",
    "上次有人说「就一个小问题」，后来我们聊到了宇宙尽头。/ask，这回呢？",
    "诸神开会，我出来透口气。五分钟够你们问个什么？/ask",
    "消息收到，拖鞋还没换。直接问就行，咱们省掉「在吗」这一步。",
    "我宣布，接下来五分钟，群里的冷知识可以申请热身了。/ask",
    "你有一个大胆的想法，我有一点不祥的预感。/ask，展开讲讲。",
    "五分钟体验卡已到账。直接问就能续杯，这事先别告诉老板。",
    "谁召唤我？我正好有空，也正好有点好奇。/ask，细说。",
    "我把小板凳搬来了。你们接着聊，有需要我插一嘴的地方就发 /ask。",
    "有人在群里捡到一只会说话的信使吗？对，就是我。/ask 投喂问题。",
    f"先别往上翻到手酸。直接问「{BOT_NAME}，刚刚聊到哪儿了？」",
)
NIGHT = (
    "谁把我从被窝里召唤出来的？最好是个大瓜。/ask，趁我还没睡回去。",
    "这个点还没睡的，咱们都别互相劝了。直接问吧，正事还是夜宵？",
    "月亮打卡下班了，我来替个班。/ask，今晚脑子里又冒出什么了？",
    "已经 {clock} 了，居然还有人比我的服务器精神。/ask，来点难的。",
    "刚把闹钟调好，枕头就给我派单了。/ask，这么晚了，什么瓜？",
)
DAY = (
    "太阳都出来营业了，我也不能输。/ask，今天第一道难题是什么？",
    "你们点的外卖到了，主菜是答案，配菜看我发挥。/ask 报菜名。",
    "工位已就绪，咖啡还在加载。直接问，有什么事值得我们一起分心？",
    "现在是 {clock}，距离我下次摸鱼还有五分钟。/ask，能不能续上就看你了。",
    "我刚给脑子开了扇窗，正好接住你们的消息。/ask，谁先来？",
)


MANUAL = (
    "收到。翅膀一收，我坐后排听着，你们聊。",
    "行，我先撤。刚才那句要是算错了，就说是另一位神说的。",
    "好嘞，小板凳给你们留着，瓜子我带走了。",
    "懂了，这段属于付费内容，我去门口等。",
    "撤了。谁也别跟宙斯说我拿公家的翅膀跑私活。",
    "遵命，嘴已拉上拉链。钥匙在你们手里。",
    "散会！我去把刚才吹出去的牛牵回来。",
    "你们继续，我把麦递回去。轻点，借的。",
    "我先下场，掌声可以折现。",
    "收到，我退到观众席。前排那个空位帮我留一下。",
    "好，今天就把话说到这……算了，再说一个字就超时了。",
    "收工。我去给脚上的翅膀做个四轮定位。",
    "行，剩下的留给你们自由发挥，我先把存在感调成零。",
    "帷幕落下。别急着鼓掌，我还在找出口。",
    "得令。刚才没接住的梗，我带回去慢慢想。",
)
TIMEOUT = (
    "五分钟到了。刚才是谁说还有最后一个问题来着？",
    "最后一粒沙落下来了。我先把沙漏翻个面，下回见。",
    "五分钟无人续杯，我把杯子洗了啊。",
    "安静了五分钟，看来问题解决了。也可能是大家都去吃饭了。",
    "五分钟一到，魔法解除。马车变回南瓜，我变回潜水员。",
    "我等了五分钟，连输入法都打了个哈欠。先撤啦。",
    "看来没有加时赛了。信使把球传回给各位。",
    "本轮彩蛋是五分钟的沉默。恭喜各位，全看完了。",
    "五分钟到了。你们先聊，我去给奥林匹斯送下一单。",
    "续杯窗口关了，店还在。下回敲门我就来。",
    "问号用完了，送你们一个句号。下回见。",
    "五分钟过去，瓜子嗑完了。我去补个货。",
    "这场没有安可，我把话筒放回架子上了。",
    "没人追问，我先把脑子切到省电模式。",
    "五分钟到点。有什么没想明白的，留给下一集的我。",
)


def rotate(lines, path):
    order = []
    if path and path.exists():
        try:
            previous = json.loads(path.read_bytes())
            if (isinstance(previous, list) and len(previous) <= len(lines)
                    and all(type(i) is int and 0 <= i < len(lines) for i in previous)
                    and len(set(previous)) == len(previous)):
                order = previous
        except ValueError:
            pass
    available = [i for i in range(len(lines)) if i not in order]
    if not available:
        available = [i for i in order if i != order[-1]]
        order = []
    index = SystemRandom().choice(available)
    if path:
        atomic_write(path, json.dumps(order + [index]).encode())
    return lines[index]


def greeting(path=None, instant=None):
    instant = instant or local_time()
    night = instant.hour >= 22 or instant.hour < 6
    line = rotate(OPENINGS + (NIGHT if night else DAY), path)
    clock = instant.strftime("%H:%M")
    return f"「{HEADER} · {clock}」" + line.format(clock=clock, challenge="失眠" if night else "吵起来")


def farewell(manual, directory=None):
    name = "stops.json" if manual else "timeouts.json"
    line = rotate(MANUAL if manual else TIMEOUT, directory/name if directory else None)
    return f"「{HEADER} · {local_time():%H:%M}」{line}"


def status_reply(until, waiting, busy, connected):
    left = max(0, int(until-now()))
    waiting = max(0, int(waiting))
    mode = (f"连聊中，本轮还剩 {left//60} 分 {left%60:02} 秒（点名、/ask 或接话后自动续时，/stop 结束）。"
            if left else "待机中，艾特我加 /ask 可单问，加 /chat 可连聊 5 分钟。")
    work = "正在答题" if busy else "当前空闲"
    if waiting:
        work = (work + "，另有 " if busy else "") + f"{waiting} 题排队"
    history = "近期记录连续" if connected else "部分更早历史未接上，不影响新提问"
    return f"「{HEADER} · {local_time():%H:%M}」在线。{mode}{work}。{history}。"
