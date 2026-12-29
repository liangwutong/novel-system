"""R03 synthetic reading exercises. This module has no client, credentials or file access."""

import hashlib
import random
from dataclasses import asdict, dataclass, fields, replace

from novel.core.material import RecordRef
from novel.core.rights.policy import fingerprint
from novel.prompts.compile import Block
from novel.writing.receive import Scene, accepts


@dataclass(frozen=True, slots=True)
class Sample:
    key: str
    label: str
    viewpoint: str
    voice: str
    place: str
    rule: str
    previous: str
    scene: Scene
    question: str

    @property
    def narration(self):
        target = (self.scene.minimum + self.scene.maximum) // 2
        return (
            f"{self.voice}这一场按约{target}个正文汉字安排。标点、空格和换行不计字数。"
            "只交连续小说原文，不加章名、说明或计数。"
        )

    @property
    def limits(self):
        return f"独立自拟试稿。只随{self.viewpoint}见闻，写到本次停点。{self.rule}"

    @property
    def basis(self):
        return (
            "这是独立创作的试写题。以下现场、已知情况及试写范围均允许主笔看到。\n"
            f"{self.narration}\n{self.place}\n{self.scene.instruction(self.viewpoint)}\n"
            f"可见前文\n{self.previous or '开篇，无前文。'}"
        )

    def blocks(self, book_id):
        prefix, _, seam = self.previous.rpartition("\n")
        parts = [("叙述", self.narration), ("现场", self.place), ("规则", self.rule)]
        if prefix:
            parts.append(("本书原段", prefix))
        parts.append(("接缝", seam or "本书开篇，无前文。"))
        return tuple(
            Block(k, v, RecordRef(book_id, f"自拟{self.label}", i, 1))
            for i, (k, v) in enumerate(parts, 1)
        )

    def job_blocks(self, request):
        task = Block(
            "任务",
            self.scene.instruction(self.viewpoint),
            RecordRef(request.book_id, "执笔任务", request.task_id, self.scene.revision),
        )
        return (task, *self.blocks(request.book_id))


SAMPLES = (
    Sample(
        "opening",
        "开篇",
        "范小满",
        "市井仙侠。第三人称跟着一个做惯小买卖的年轻人看世面。",
        "春汛第一天。洗剑河上有座浮桥，修士过桥前须寄剑，回来认领。管寄剑的老冯去吃喜酒，范小满好容易争来顶一天班的差事。"
        "他跟娘打赌，今晚上要靠本事给家里添一道荤菜。站在桥头就闻得见对岸卤肉摊的味儿。",
        "领剑要交竹筹。断剑也算一件，存剑人认的就是原物。范小满见过修士打架，自己连一道剑气也使不出来。"
        "老冯只教他认筹上的缺口，旁的靠他自己。",
        "",
        Scene(
            1,
            1,
            1,
            900,
            1400,
            "范小满独自接班，第一笔生意上门",
            "有人拿着另一半断剑来领同一柄剑，范小满认出缺口严丝合缝",
            "一个客人交还真筹，范小满已经把寄存的半截剑还给他。后来的人没有竹筹",
            "两位客人的来历和脾气、头一笔生意如何过手、范小满挣到什么，谁还留在桥上",
            trial=True,
        ),
        "第一笔买卖哪儿让你相信小满真能看好这摊子？另半截剑露面时，你最想先问谁什么？",
    ),
    Sample(
        "argument",
        "争执",
        "陆衡",
        "九十年代末，北方小城的厂子。贴着陆衡写，用车间里说得出口的话。",
        "三车间只剩一台能干精活的车床。厂里定了今天拆走抵债，四点汽车进院，现在三点二十。"
        "陆衡跑了半个月才从县农机站揽回做销轴的活，得先交两根样件。他曾替师父董长河垫过医药费，师徒俩都不跟人提。",
        "陆衡和老董都清楚，机床一动，样件今天就交不了。拆装班按趟拿钱，白跑这一趟厂里不补。"
        "陆衡手里只有试做的条子，大单还没人签。陆衡听老董说过替人担了一笔账，不知道对方是谁。",
        """车间门口停了辆板车。拆装班的老刘把一条棉被铺在车上，问陆衡：“你师父要搁哪头？”
“抬床头。腰不好，走的时候轻点。”
“成。你去问问他，自己个儿上来，还是我们拿绳捆？”
陆衡顺着他拿下巴指的方向一看，老董搬了把藤椅，正坐在车床跟前解鞋带。
这老头，嘴上说再不管闲事，真有人来拆车，八匹马也拉不走他。
陆衡乐了，快步过去把帆布兜往床头箱上一搁。两截圆钢，咣当一声。兜里还有一张条子，农机站的章刚盖，往手上蹭红。
“师父，您让让。给我半个钟头。”
老董脱了鞋，从鞋窠里摸出把小钥匙，冲老刘招招手：“电闸箱的。先断电。”
陆衡把兜上的扣子又扣了一遍。
“董师傅，您这是什么意思？”""",
        Scene(
            6,
            2,
            1,
            700,
            1100,
            "陆衡这声董师傅刚出口",
            "老刘拿到一个眼下就能照办的准话，汽车还没进院",
            "老董有放车走的切身理由。陆衡得替自己的主意担一份实在的风险，不能拿未签的订单充数",
            "老董替谁担保、两人各能让到哪一步、老刘有没有自己的打算，以及眼下到底听谁的",
            trial=True,
        ),
        "你在哪一句听出了称呼的变化？有没有一刻你觉得自己先前站错了边？",
    ),
    Sample(
        "daily",
        "日常互动",
        "唐易",
        "当代小城，第一人称。唐易是个经营早餐铺的年轻人，喜欢拿自己打趣。",
        "我和从前睡上铺的蒋大志合伙开了三个月早餐铺。今天头一回歇半天。"
        "我想多睡一会儿，蒋大志攒了两张下午场的电影票。店里养着一只会学人说话的八哥，叫财务。",
        "蒋大志在早市上跟卖菜的一分钱也较真儿。电影票是咱俩从前说好的头一笔分红，谁请谁还没定。"
        "睡下前我只听过财务学他叫卖，没听它说过一句完整的人话。",
        """我这人特别能吃苦。不让我吃，我还能多活两年。
所以礼拜三宣布下午歇业，最后一个客人前脚走，我后脚就把卷帘门拽下来，一口气拽到脚背。
外头有人拍门。
“包子卖光啦！”
“那我呢？”
我又把门拽起来一人高，放蒋大志进来。
他去市场换了两个笊篱，回来时腋下多夹了块海绵垫，说路过沙发店捡的边角料，往三条长凳上一铺，刚好够我伸腿。
“放心睡。到点我叫你。”
认识快十年，蒋大志就没拿这么温柔的口气跟我说过话。我心里一热，决定今天让他请。
睡到半道，耳朵边上有人窸窸窣窣数钱。我闭着眼，小声提醒他：“我裤兜里还有五毛。”
笼子里有人脆生生地接了一句：“他请，他请！”
我睁开眼。蒋大志正往笼子里塞第三颗瓜子仁。""",
        Scene(
            9,
            1,
            1,
            700,
            1100,
            "我跟蒋大志隔着鸟笼对上眼",
            "我俩从店里出发去看电影",
            "这笔小账得有个着落。门上挂的歇业牌翻了面，得有人发现",
            "钱怎么算、财务还能学会什么、谁动过牌子，临出门再忙活点什么",
            trial=True,
        ),
        "这两个人熟在哪个小动作上？哪句玩笑你愿意留，哪句让你觉得两个人在等着抖包袱？",
    ),
    Sample(
        "contest",
        "胜负将分",
        "于航",
        "社区篮球联赛。第三人称近距离跟随于航，场外的事只从他在场上能听见、看见的地方进来。",
        "半场三对三决胜局。于航一队九比十落后，先到十一分就赢，弧外进球两分，弧内一分。"
        "于航、老蔡、小贺第一次搭队进决赛。赢的队能在这片翻修后的球场上留下三个名字。"
        "于航下周就到外地上班，今后难再凑齐这三个人。",
        "本场每次进球换发。接发后十二秒内须出手，打铁后攻方可直接补篮。于航知道小贺左手不灵，右底角是他的准点。"
        "对面四号是于航同一栋楼长大的表哥，从小就摸得准他那两下。",
        """小贺今天的第四个三不沾，叫场边一个穿背心的小孩用肚皮接住了。
小孩还要扔回来。他爸说：“先别扔，等会儿他还得找你。”
连老蔡都笑了。笑完，人家在他头上轻轻巧巧擦了个板，十分。
于航拿球去弧顶。对面的四号伸手要球，他把球在地上多拍了一下，趁这一下回头找小贺。
小贺走到了左边。
“回来。”于航说。
“我在这儿拉开。”
“你在那儿，人家肯出来吗？”
小贺往篮下一看。防他那人正扶着膝盖，在油漆区里喘粗气。
他们三个从十六支队里挤出来，一共投进了二十三个远球。于航记得很清楚，小贺占了十七个。
“右边。”他又说了一遍。
小贺踩着底线跑过去。四号把球往于航胸前一递，压低身子，笑嘻嘻地问：“还是老样子？”
计时器响了一声。""",
        Scene(
            18,
            3,
            1,
            700,
            1100,
            "于航接过四号递回的球，十二秒开始走",
            "第一次出手的球碰到篮筐，球还没落下来",
            "小贺在这一攻里做了件叫于航没料到的事。场上攻防得对得上，胜负尚未揭晓",
            "谁出手、从哪儿投、四号防住了什么，老蔡和小贺怎么参与",
            trial=True,
        ),
        "不翻回去看，出手时你能说清小贺和四号各在哪儿吗？什么时候你开始盼着某个人来投？",
    ),
    Sample(
        "convergence",
        "多线会合",
        "杜七",
        "架空古代驿路悬疑，第三人称。杜七跑过三年短驿，熟门熟路，看事情有他的先后。",
        "清河驿今夜大雪封道。杜七替病中的姐姐看守灶房，天明前若找不回她经手的失马，赔银足够把一家压垮。"
        "东厢住着带赈粮簿赴府的梁典史，戏班借住草棚。杜七今天自西渡步行回来，知道渡口已经封冻。",
        "杜七只知道他眼见耳闻的事。官印、封套都在梁典史手里。戏班的阿照是杜七同乡，小时候常替他挨罚。"
        "在场人认得驿里那匹缺了半边耳朵的青马。",
        """灶门里烤着三双鞋，最小的那双已经焦了边。
阿照用火钳把它夹出来闻了闻，说：“得，这下不找也得找了。人找不着，我赔双鞋。人回来了，我也赔双鞋。”
鞋是戏班里那个翻跟头的孩子的。吃罢晚饭，孩子穿着戏靴出去撒尿，到敲二更还没回来。
杜七把灶边的位置让给他，掀帘出去。马棚里空着的那个槽头已经叫人擦过，连他搁在上头的半瓢豆子都不知去向。
东厢倒还有人未睡。梁典史叫住他，问这儿离西渡有几里。
“十一里。大人要过河？”
“有人给我送了张条子，说是西渡的粮船到了，叫我去验一验。”
梁典史只把条子露了个角，又缩回袖里。他脚下并排摆着两口藤箱，左边那口的锁眼里，塞着点银光闪闪的东西。
杜七在戏班子的靴底见过那种小亮片。
院门外忽然响起三下马蹄。头两下挨着，末一下隔了半晌，像有只脚在雪里拔不出来。
阿照从灶房里冲出来，手上还提着那双鞋。
门闩一抽，那匹少了半边耳朵的青马把脑袋伸了进来。""",
        Scene(
            24,
            2,
            1,
            700,
            1100,
            "青马探头，杜七尚未看见马背",
            "杜七不得不当着众人的面向一个人开口讨一样东西",
            "寻马、找孩子和西渡验粮的事在驿院里碰到一起。至少有一件眼下非办不可的事因此换了经手人",
            "马带回来什么、孩子的去处、几个人说几分真话、杜七开口向谁讨什么。西渡仍然封冻",
            trial=True,
        ),
        "哪两件旧事在你心里先碰上了？哪条线靠人物当下的选择牵动了另一条？还有哪儿看不明白？",
    ),
)
_REPEAT = next(s for s in SAMPLES if s.key == "argument")
RUNS = (*((s, False) for s in SAMPLES), (_REPEAT, True))


class SequenceSample(Sample):
    """Same facts and stop. Reorder the assignment for an isolated continuity test."""

    @property
    def narration(self):
        scene = self.scene
        target = scene.minimum + (scene.maximum - scene.minimum) // 3
        return (
            f"{self.voice}接着人物手上的事写。正文约{target}个汉字，标点与换行不计。只交小说原文。"
        )

    def blocks(self, book_id):
        from dataclasses import replace

        basic = super().blocks(book_id)
        s = self.scene
        timeline = (
            f"{self.rule}\n这场从这里接起，{s.start}。\n"
            f"到停笔前，以下变化已经在场上发生，{s.required}。\n"
            "人物改口要有当下的缘故。留心刚交出去的东西在谁手里，约好的时间还剩多少。\n"
            f"最后一刻才写到，{s.stop}。停在这一刻，后面的解释留给下一场。"
        )
        return tuple(replace(b, text=timeline) if b.slot == "规则" else b for b in basic)


SEQUENCES = tuple(
    (SequenceSample(**{f.name: getattr(s, f.name) for f in fields(Sample)}), enabled)
    for s, enabled in RUNS
)


class ScaleSample(Sample):
    """The shared W04 guidance is the only visible treatment in this matched scene."""

    @property
    def narration(self):
        return self.voice


def _openings():
    from novel.planning.scale import scene_context

    from .reading_cases import ROAD, ROAD_SCALES

    scene = Scene(
        1,
        1,
        1,
        1000,
        1000,
        "罗峥回来结五年来最后一趟的脚钱，来托信的人在驿铺门口喊他小杜",
        "杜柳也当面报了自己的名字，两人要争同一趟活",
        "来人本来要把青崖村的信交给杜家驿铺。罗峥决定用自己的名字接这趟活。信还没交到谁手里",
        "这笔脚钱是怎样结的，罗峥怎么发现路挪了，他和杜柳怎样开口，谁还在场",
        trial=True,
    )
    for key, (form, target) in zip(
        ("road_30w", "road_150w", "road_300w"), ROAD_SCALES, strict=True
    ):
        guide = scene_context(dict(form=form, target_chars=target), None, 1, 1, 1, 1, False)
        yield (
            ScaleSample(
                key,
                "山路开篇",
                "罗峥",
                ROAD.viewpoint + "。" + guide,
                ROAD.premise,
                "杜柳是师父的女儿，罗峥的师姐。她想保住驿铺。只写此刻能见闻的事，不能把远期结果写成事实。",
                "",
                scene,
                "读到两人争这趟活，你怎样看他们过去五年的关系，接下来想看什么？",
            ),
            False,
        )


SCALES = tuple(_openings())


def _focused():
    from novel.planning.scale import scene_focus

    from .reading_cases import ROAD_SCALES

    for (sample, mode), (form, _) in zip(SCALES, ROAD_SCALES, strict=True):
        focus = scene_focus({"form": form}, opening=True, closing=False, more=False)
        yield replace(sample, key=sample.key + "_focus", voice=sample.voice + focus), mode


FOCUSED = tuple(_focused())


def _receipts():
    """Held-out scene. Identical seam, motives, options and end condition at each scale."""
    from novel.planning.scale import scene_context, scene_focus

    from .reading_cases import ROAD, ROAD_SCALES

    scene = Scene(
        2,
        1,
        1,
        1000,
        1000,
        "杜柳摊着手，等罗峥把真回执给她看",
        "回执已毁、无法领赏；杜柳在场，得知缘由后已改了先前的打算；两人都还在廊下",
        "让读者看清罗峥为何当着杜柳的面亲手撕毁自己好不容易才拿到的真回执，杜柳原本要做什么，得知缘由后怎样改变主意。让行动或话语表明她的决定，留在当场。",
        "他沿路经历过什么、撕毁的原因及代价、师姐的反应和新选择、两人的相处方式",
        trial=True,
    )
    seam = """药铺的门关了。廊下只剩了他们两个。
杜柳把湿透的袖口翻上去，摊开右手。
罗峥把回执又往自己跟前挪了挪。
“我又不抢你的。”她说，“让我看看，你这回签的什么名？”"""
    place = (
        ROAD.premise
        + "\n罗峥已经以自己的名字接下这趟差事，亲手把信送进了青崖村，收信的郎中按了指印。罗峥拿着唯一的真回执出了村，回到镇上药铺廊下。师姐杜柳在这儿等他。"
    )
    rule = "杜柳急着拿钱赎回驿铺，先前提出罗峥肯回来帮她就一人一半。罗峥觉得自己当年就吃过这句许诺的亏。回执一毁，谁也不能凭它领赏。罗峥只能从所见所闻判断杜柳心意。"
    for name, (form, target) in zip(
        ("receipt_30w", "receipt_150w", "receipt_300w"), ROAD_SCALES, strict=True
    ):
        spec = dict(form=form, target_chars=target)
        guide = scene_context(spec, None, 2, 1, 1, 1, False) + scene_focus(
            spec, opening=False, closing=False, more=False
        )
        yield (
            ScaleSample(
                name,
                "山路回执",
                "罗峥",
                ROAD.viewpoint + "。" + guide,
                place,
                rule,
                seam,
                scene,
                "哪一刻让你信他宁愿白跑这一趟？师姐改变主意后，你觉得她接下来会做什么？",
            ),
            False,
        )


RECEIPTS = tuple(_receipts())


def _choices():
    from novel.planning.scale import CONTINUATION

    return tuple(
        (replace(s, key=s.key + "_choice", voice=s.voice + CONTINUATION), mode)
        for s, mode in RECEIPTS
    )


CHOICES = _choices()


# One approved, visible fact changes the cost of cashing in. No proposed dialogue,
# stage directions or answer about what the sister should choose.
def _causes():
    prior = (
        "\n这镇上，一兑付探路钱，柜上就把回执钉在行门口，驮队照着上面的路印出发。"
        "师姐和罗峥都知道，往年不少人守在门外，等不及问跑腿的就上了山。"
        "只有罗峥见过，回来时驮队要过的石梁已经挪了半尺。他一个人能侧身过去，驮着药篓的骡子过不去。"
    )
    for sample, mode in CHOICES:
        yield (
            replace(
                sample,
                key=sample.key.removesuffix("_choice") + "_cause",
                place=sample.place + prior,
            ),
            mode,
        )


CAUSES = tuple(_causes())


# R03 comparison only. Keep the last accepted prompt and story facts stable.
_TURN = (
    "设身处地想一想，这两个人各自是来办什么事的，当场谁已经动了手，"
    "谁还来得及拦、改口或反悔。若有人把自己的退路也断了，"
    "让读者能从眼前局面体会为什么偏在这时候。"
    "他们有交情，也有各自的算盘。该直说的可以直说，彼此都懂的旧事不必讲给对方听。"
    "到停点就收住。"
)
TURNS = tuple(
    (replace(s, key=s.key.removesuffix("_cause") + "_turn", voice=s.voice + _TURN), mode)
    for s, mode in CAUSES
)


def _harbor():
    """Same local decision and stopping point. Only the commission changes."""
    from .reading_cases import TAPE

    scene = Scene(
        1,
        1,
        1,
        1100,
        1500,
        "江早在岛上看见有人质疑预告片，拨通了邵冬的电话",
        "邵冬答应了眼下能帮的那一件事，两人这通电话刚刚挂断",
        "江早要争取邵冬替她进带库，邵冬也有自己要保住的东西。写清这通电话到底谈成了什么",
        "两人从前如何相处、各自肯把话说到哪一步、达成的具体条件、身边其他人和事",
        trial=True,
    )
    for level in ("short", "regular", "detailed"):
        yield (
            SequenceSample(
                "harbor_" + level,
                "停播前夜",
                "江早",
                TAPE.viewpoint + "。",
                TAPE.text(level),
                "委托中的后续要求只说明故事去向。此刻还没有人核过原带，江早只能从电话里听见邵冬那边的事。",
                "",
                scene,
                "哪一刻你相信邵冬愿意去，江早为此具体让出了什么？",
            ),
            False,
        )


HARBOR = tuple(_harbor())


def _dates():
    from .reading_cases import TAPE_DATES

    original, high = HARBOR[1]
    return replace(original, key="harbor_dates", place=TAPE_DATES.text()), high


# Read the same two cuts with one additional instruction, without replacing the first set.
SEAMS = tuple(
    (
        replace(
            s,
            key=s.key + "_seam_flex",
            voice=s.voice
            + "接缝末句已经写完。接着它引起的反应往下写，原来的话归原来的人，已发生的动作不再演一遍。",
        ),
        mode,
    )
    for s, mode in SEQUENCES
    if not mode and s.key in {"argument", "convergence"}
)

# Dispatch, comparison and readback must agree about the same frozen set.
STUDIES = (SCALES, FOCUSED, RECEIPTS, CHOICES, CAUSES, TURNS, HARBOR, (_dates(),), SEAMS)


def readers(records, *, mapping=None):
    """Arrange six T12 receipts already checked by the caller. Never persist or dispatch."""
    cases = {(s.key, thinking): s for s, thinking in RUNS}
    drafts = {}
    for key, thinking, receipt, body in records:
        sample = cases.pop((key, thinking), None)
        if (
            type(thinking) is not bool
            or sample is None
            or not isinstance(receipt, str)
            or not receipt.strip()
            or receipt in drafts
            or not isinstance(body, str)
            or not accepts(body, sample.scene)
        ):
            raise ValueError("invalid_voice_draft")
        drafts[receipt] = sample, thinking, body
    if cases:
        raise ValueError("incomplete_voice_trials")

    if mapping is None:
        order = list(drafts)
        random.SystemRandom().shuffle(order)
    else:
        try:
            order = [mapping[k]["receipt"] for k in sorted(mapping)]
            if len(order) != len(drafts) or set(order) != drafts.keys():
                raise ValueError("changed_voice_trials")
        except (KeyError, TypeError) as error:
            raise ValueError("changed_voice_trials") from error

    private = {}
    pages = []
    notes = [
        "# 初读记录",
        "阅读人及身份　＿＿　　日期　＿＿　　阅读范围　＿＿",
        "先连读前文与稿件。只记当时的感受和位置，读完再翻到任务页。",
    ]
    questions = ["# 读后再看任务"]
    for i, receipt in enumerate(order, 1):
        label = f"稿件 {i:02}"
        sample, thinking, body = drafts[receipt]
        private[label] = dict(
            key=sample.key,
            thinking=thinking,
            receipt=receipt,
            sample_sha256=fingerprint(asdict(sample)),
            text_sha256=hashlib.sha256(body.encode()).hexdigest(),
        )
        full = f"{sample.previous}\n{body}" if sample.previous else body
        pages.append(f"{label}\n\n{full}")
        notes.append(
            f"## {label}\n第一次想往下读或停下来的位置、当时知道的事与期待　＿＿\n人物和动作是否清楚，愿不愿意再读一章，为什么　＿＿"
        )
        questions.append(
            f"## {label}\n{sample.scene.instruction(sample.viewpoint)}\n{sample.question}\n"
            "接续处的语气和称呼、动作、解释分寸和人物发挥余地，举出实际句段　＿＿"
        )
    if mapping is not None and private != mapping:
        raise ValueError("changed_voice_trials")
    pair = "与".join(label for label, meta in private.items() if meta["key"] == _REPEAT.key)
    notes.extend(questions)
    notes.extend(
        (
            "# 本地对读",
            f"{pair}接自同一处。分别记值得保留的地方、共同缺陷、反例与意见分歧。无把握处可留空。\n＿＿",
            "对照作品、作者、版本、合法出处与章段，阅读许可、是否参与本轮生成及证据，相近处和局限　＿＿\n缺少合适参照时记未对读。只记自己的观察。\n与原文对读后，哪些判断发生变化，各稿还共同缺了什么　＿＿",
            "完成初读后，在项目内另开 contracts/voice-reading.md 选读相近的公开原文。先独立阅读，再看观察。",
            "上述稿号共同问题在各稿的具体句段　＿＿　支持其他解释的反例　＿＿　读者之间的分歧　＿＿",
            "有无与参照不同但更有效的处理，具体原因　＿＿　哪些差别来自视角、篇幅或叙事位置　＿＿",
            "读完后再查配置。观察与原因推测分列，写明拟改的单项条件、复验稿号、新情境表现和取舍　＿＿",
        )
    )
    return "\n\n\n".join(pages), "\n\n".join(notes), private
