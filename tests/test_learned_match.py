"""Synthetic, offline regression tests. No meeting folders or services."""
import unittest
from unittest.mock import patch
from pathlib import Path

import learned_match as lm


def entry(term, kind="模块", anchors=("模块","信号","寄存器","接口","module","RTL")):
    return dict(term=term, kind=kind, anchors=list(anchors))


DMA = entry("dma_bridge_v2")
PROJECT = entry("AuroraChip", "项目", ["项目","工程","代号","project"])
TERM = entry("API 2.0","术语",["接口","版本"])
SHORT = entry("dma_bridge")


class LearnedMatchTest(unittest.TestCase):
    def unchanged(self, text, entries, second=""):
        result, reasons, _ = lm.apply(text,second,entries)
        self.assertEqual(text,result)
        self.assertFalse(reasons)

    def test_spelling_and_numeric_identity(self):
        for text, term, expected, kind in [
            ("检查 dma bridge v2 模块。",DMA,"检查 dma_bridge_v2 模块。","模块名"),
            ("D M A Bridge V2 里的寄存器",DMA,"dma_bridge_v2 里的寄存器","模块名"),
            ("检查模块DMA BRIDGE V2。",DMA,"检查模块dma_bridge_v2。","模块名"),
            ("这个项目用 aurora chip。",PROJECT,"这个项目用 AuroraChip。","项目名"),
            ("PROJECT AURORACHIP",PROJECT,"PROJECT AuroraChip","项目名"),
            ("项目代号 aurorachip",PROJECT,"项目代号 AuroraChip","项目名"),
            ("接口 api 2.0 延迟 -0.10 纳秒",TERM,"接口 API 2.0 延迟 -0.10 纳秒","专业术语")
        ]:
            with self.subTest(text=text):
                result, reasons, uncertain=lm.apply(text,"",[term])
                self.assertEqual(result,expected)
                self.assertFalse(uncertain)
                self.assertIn("已学习的"+kind,reasons[0])
                self.assertEqual(lm.apply(result,"",[term]),(result,[],False))

    def test_chinese_requires_exact_characters_and_own_context(self):
        project=entry("星云计划","项目",["项目","工程"])
        self.assertEqual(lm.apply("项目 星 云 计 划 开工了","",[project])[0],
                         "项目 星云计划 开工了")
        self.unchanged("项目 星 云 记 划",[project],"项目 星云计划")
        self.unchanged("星 云 计 划",[project])
        self.unchanged("项目 名 称",[entry("项目名称","项目",["项目"])])
        self.assertEqual(lm.apply("请检查 时 钟 门 控 接口","",[entry("时钟门控","术语")])[0],
                         "请检查 时钟门控 接口")

    def test_context_must_be_local_literal_and_external(self):
        for text in ("今天的 dma bridge v2。","模块还没确定。dma bridge v2",
                     "模块，dma bridge v2","模块"+"相隔很远"*7+"dma bridge v2",
                     "moduleName dma bridge v2","请看 /work/RTL/src 文件，dma bridge v2",
                     "RTL_test 里的 dma bridge v2","项目 aurora chips"):
            with self.subTest(text=text):
                self.unchanged(text,[DMA,PROJECT],text)
        for anchors in ([],[".*"],["今天"],["这个"],["A"],[None]):
            self.unchanged("今天 这个 A dma bridge v2 模块",[entry("dma_bridge_v2",anchors=anchors)])
        self.unchanged("aurora chip",[PROJECT],"项目 AuroraChip")

    def test_incomplete_word_requires_second_and_anchor(self):
        text="检查 dma bridg 模块"
        for second in ("","检查 dma bridg 模块","检查 dma board 模块","其他框架"):
            value,reasons,doubt=lm.apply(text,second,[SHORT])
            self.assertEqual((value,reasons),(text,[]))
            self.assertTrue(doubt)
        for second in ("检查 DMA Bridge 模块","检查 dma_bridge 模块"):
            value,reasons,doubt=lm.apply(text,second,[SHORT])
            self.assertEqual(value,"检查 dma_bridge 模块")
            self.assertFalse(doubt)
            self.assertIn("二次转写",reasons[0])
        self.unchanged("检查 dma bridg",[SHORT],"检查 dma bridge 模块")
        for raw in ("dma bri","dma birdge","dma br","dma","d bridge","dma bridgeX","dmabridg","dm abridg"):
            self.unchanged("检查 "+raw+" 模块",[SHORT],"检查 dma bridge 模块")
        self.unchanged("项目 aurora chi",[PROJECT],"项目 AuroraChip")
        self.unchanged("检查 dma bridg v2 模块",[DMA],"检查 dma bridge v2 模块")

    def test_immutable_identifiers_and_paths(self):
        for text in ("dma_bridge_v2","DMA_BRIDGE_V2","dmaBridge","AuroraCHIP",
                     "foo_dma bridge v2","dma bridge v2_more","dma bridge v2.sv",
                     "top.dma bridge v2","foo/dma bridge v2","$dma bridge v2",
                     "dma bridge v2[3]","--dma bridge v2","dma bridge v2()",
                     "dma bridge v2@example.com","https://example.org/dma bridge v2",
                     r"C:\test\dma bridge v2","/mnt/code/dma bridge v2",
                     "\x60dma bridge v2\x60","dma bridge v2:read","dma bridge v2=7"):
            with self.subTest(text=text):
                self.unchanged("项目 模块 "+text,[SHORT,DMA,PROJECT])

    def test_second_conflicts_do_not_rename(self):
        text="项目 aurora chip 不要发布 1.5，指标为 -0.01。"
        for second in (text.replace("1.5","1.6"),text.replace("-0.01","0.01"),
                       text.replace("不要","建议"),text.replace("aurora","other")):
            with self.subTest(second=second):
                self.assertEqual(lm.apply(text,second,[PROJECT]),(text,[],True))
        for wrong in ("dma bridge v3","dma bridge v20","dma bridge v2.0","dma bridge 2",
                      "dma bridge v-2","dma bridge v+2","dma bridge -v2"):
            self.unchanged("模块 "+wrong,[DMA],"模块 dma_bridge_v2")
        for wrong in ("api 2","api 2.1","api -2.0","api 2.00","api 20"):
            self.unchanged("接口 "+wrong,[TERM],"接口 API 2.0")
        for name in ("not_ready","no_sync","minus_sign","disable_path","high_voltage"):
            self.unchanged("模块 "+name.replace("_"," "),[entry(name)])

    def test_entry_order_conflicts_and_lexicon_precedence(self):
        first,other = entry("clockPort"),entry("clock_port")
        for items in ([first,other],[other,first]):
            self.assertEqual(lm.apply("clock port 模块","clock port 模块",items),
                             ("clock port 模块",[],True))
        self.unchanged("reset sync 模块",[entry("reset_sync")])
        self.unchanged("rtl 设计模块",[entry("Rtl")])
        with patch.object(lm,"LEXICON",Path(__file__).with_name("nonexistent-lexicon.tsv")):
            self.unchanged("dma bridge v2 模块",[DMA])

    def test_no_private_content_or_other_meeting_suggestions(self):
        for raw in ("项目 aurora chip 的密码","模块 dma bridge v2 涉及密钥",
                    "API Key 对应模块 dma bridge v2"):
            self.unchanged(raw,[DMA,PROJECT])
        self.unchanged("项目 aurora chip",[dict(PROJECT,enabled=False)])
        self.unchanged("项目 aurora chip",[])
        self.unchanged("项目 aurora chip",[entry("AuroraChip","人名",["项目"])])
        text="项目 aurora chip，另一个模块资料待定"
        result,reasons,_=lm.apply(text,"",[PROJECT,DMA,entry("OtherClientName")])
        self.assertEqual(result,"项目 AuroraChip，另一个模块资料待定")
        self.assertNotIn("OtherClient",result+str(reasons))
        self.assertNotIn("dma_bridge_v2",result+str(reasons))
        self.assertFalse(lm.apply("今天继续讨论","",[PROJECT,DMA])[2])

    def test_batch_limit_and_no_meeting_state(self):
        raw="模块 dma bridge v2"
        invalid=[None,[],{},dict(DMA,kind=["模块"]),dict(DMA,term="[.*]"),
                 dict(DMA,term="dma\nbridge"),dict(DMA,term="D"*1000)]
        self.unchanged(raw,invalid)
        noise=[entry("stub_design_"+str(i)) for i in range(1000)]
        self.unchanged(raw,noise+[DMA])
        self.assertEqual(lm.apply(raw,"",noise[:999]+[DMA])[0],"模块 dma_bridge_v2")
        self.unchanged(raw,noise)

    def test_index_is_scoped_and_reusable(self):
        candidate=dict(PROJECT,enabled=False,anchors=PROJECT["anchors"].copy())
        self.assertTrue(lm.valid_entry(candidate))
        self.assertFalse(lm.prepare([candidate]))
        candidate["enabled"]=True
        index=lm.prepare([candidate])
        self.assertTrue(index)
        self.assertIs(lm.prepare(index),index)
        candidate["anchors"].clear()
        with patch.object(lm,"_reserved",side_effect=AssertionError("index rebuilt")):
            for i in range(4):
                self.assertEqual(lm.apply("项目 aurora chip","",index)[0],"项目 AuroraChip")
        self.assertFalse(lm.prepare([candidate]))
        for data in [entry("reset_sync"),entry("x-y"),entry("Aurora-2"),entry("-secret"),
                     entry("foo@bar"),entry("a/b"),entry("Falcon-X2",anchors=[])]:
            self.assertFalse(lm.valid_entry(data),data)

    def test_hyphenated_names_preserve_operators_and_numbers(self):
        index=lm.prepare([dict(PROJECT,term="Falcon-X2")])
        for spoken in ("falcon x2","falcon X 2","FALCON x2"):
            a,b,c=lm.apply("项目 "+spoken+" 计划", "项目 Falcon-X2 计划",index)
            self.assertEqual(a,"项目 Falcon-X2 计划")
            self.assertFalse(c)
            self.assertTrue(b)
        for spoken in ("falcon - x2","falcon-x2","falcon x3","falcon x2.0",
                       "falcon x-2","falcon x+2","falcon x2 - 3","a = falcon x2"):
            self.unchanged("项目 "+spoken,index,"项目 Falcon-X2")


if __name__=="__main__":
    unittest.main()
