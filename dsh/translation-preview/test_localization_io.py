import hashlib
import tempfile
import unittest
from pathlib import Path

from lxml import etree

from localization_io import MQ, NS1, NS2, NS22, SDL, TOKEN, run


def xliff1(units, target="en-US"):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<?keep work?><xliff xmlns="{NS1}" xmlns:mq="MQXliff" xmlns:sdl="{SDL[1:-1]}" version="1.2">
<file source-language="zh-CN" target-language="{target}" original="ui" datatype="plaintext">
<header><skl><external-file href="keep.bin"/></skl></header><body>{units}</body></file></xliff>'''


class LocalizationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name, "attachment-without-extension")
        self.output = Path(temp.name, "translated.xlf")

    def read(self, text, **kwargs):
        self.source.write_text(text, encoding="utf-8")
        return run({"op": "read", "input": self.source, **kwargs})

    def export(self, read, translations, **kwargs):
        return run({"op": "export", "input": self.source, "output": self.output, "expectedHash": read["hash"],
                    "translations": translations, **kwargs})

    def test_chinese_script_metadata_matches_only_compatible_locale(self):
        units = '<trans-unit id="a"><source>Play</source></trans-unit>'
        source = xliff1(units, target="zh-Hans").replace('source-language="zh-CN"', 'source-language="en"')
        read = self.read(source, sourceLanguage="en", targetLanguage="zh-CN")
        row, = read["segments"]
        self.export(read, {row["id"]: "开始"}, sourceLanguage="en", targetLanguage="zh-CN")
        out = etree.parse(str(self.output))
        ns = "{" + NS1 + "}"
        self.assertEqual(out.find(".//" + ns + "file").get("target-language"), "zh-Hans")
        self.assertEqual(out.find(".//" + ns + "target").text, "开始")
        for declared, selected in [("zh-Hans", "zh-TW"), ("zh-Hant", "zh-CN"), ("zh-HK", "zh-TW")]:
            with self.subTest(declared=declared, selected=selected), self.assertRaisesRegex(ValueError, "目标语言"):
                self.read(xliff1(units, target=declared), targetLanguage=selected)
        traditional = self.read(xliff1(units, target="zh-Hant"), targetLanguage="zh-TW")
        self.assertEqual(traditional["targetLanguage"], "zh-Hant")

    def test_memoq_12_native_codes_locks_and_modes(self):
        text = xliff1('''<trans-unit id="a" mq:status="NotStarted"><source>点<g id="1">这里</g><x id="2"/>！</source></trans-unit>
<trans-unit id="b" mq:locked="locked"><source>锁定</source></trans-unit>
<trans-unit id="c" mq:status="ManuallyConfirmed"><source>完成</source><target>Done</target></trans-unit>
<trans-unit id="d"><source>草稿</source><target>Draft</target></trans-unit>
<group translate="no"><trans-unit id="e"><source>保护</source></trans-unit></group>''')
        read = self.read(text, fileName="demo.mqxliff", targetLanguage="en")
        self.assertEqual(len(read["segments"]), 1)
        row, = read["segments"]
        self.assertEqual(row["text"], "点⟦X1⟧这里⟦X2⟧⟦X3⟧！")
        self.assertEqual(set(x["target"] for x in self.read(text, mode="review")["segments"]), {"Done", "Draft"})
        self.assertEqual(len(self.read(text, mode="source")["segments"]), 5)
        receipt = self.export(read, {row["id"]: "Click ⟦X1⟧here⟦X2⟧⟦X3⟧!"}, targetLanguage="en")
        self.assertEqual(receipt["written"], 1)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), read["hash"])
        out = etree.parse(str(self.output))
        ns = "{" + NS1 + "}"
        self.assertEqual(out.find(".//" + ns + "file").get("target-language"), "en-US")
        a = out.find(".//" + ns + 'trans-unit[@id="a"]')
        self.assertEqual(a.get(MQ + "status"), "MachineTranslated")
        self.assertEqual(a.find(ns + "source/" + ns + "g").text, "这里")
        self.assertEqual(a.find(ns + "target/" + ns + "g").text, "here")
        self.assertEqual(out.find(".//" + ns + 'trans-unit[@id="c"]').get(MQ + "status"), "ManuallyConfirmed")
        self.assertIsNone(out.find(".//" + ns + 'trans-unit[@id="b"]/' + ns + "target"))
        self.assertEqual(out.getroot().getprevious().target, "keep")

    def test_sdl_segment_keys_status_and_untouched_targets(self):
        seg = '''<trans-unit id="u"><source>一二三</source>
<seg-source><mrk mtype="seg" mid="1">一</mrk><mrk mtype="seg" mid="2">二</mrk><mrk mtype="seg" mid="3">三</mrk></seg-source>
<target><mrk mtype="seg" mid="3">Three</mrk><mrk mtype="seg" mid="1"/><mrk mtype="seg" mid="2"/></target>
<sdl:seg-defs><sdl:seg id="1"/><sdl:seg id="2" locked="true"/><sdl:seg id="3" conf="ApprovedTranslation"/></sdl:seg-defs>
</trans-unit>'''
        read = self.read(xliff1(seg))
        row, = read["segments"]
        self.assertEqual(row["text"], "一")
        self.export(read, {row["id"]: "One"})
        root = etree.parse(str(self.output))
        ns = "{" + NS1 + "}"
        markers = root.findall(".//" + ns + "target/" + ns + "mrk")
        self.assertEqual([(m.get("mid"), m.text) for m in markers], [("3", "Three"), ("1", "One"), ("2", None)])
        self.assertEqual(root.find(".//" + SDL + 'seg[@id="1"]').get("conf"), "Draft")
        self.assertEqual(root.find(".//" + SDL + 'seg[@id="2"]').get("locked"), "true")

    def test_sdl_missing_target_and_ambiguous_alignment(self):
        seg = '''<trans-unit id="u"><source>一二</source><seg-source><mrk mtype="seg" mid="a">一</mrk>
<mrk mtype="seg" mid="b">二</mrk></seg-source></trans-unit>'''
        read = self.read(xliff1(seg))
        self.export(read, {row["id"]: "T" for row in read["segments"]})
        self.assertEqual(len(etree.parse(str(self.output)).xpath('//*[local-name()="target"]/*')), 2)
        for structure in ['<target><mrk mtype="seg" mid="other"/></target>', '<target>unsegmented translated text</target>']:
            bad = self.read(xliff1(seg.replace("</trans-unit>", structure + "</trans-unit>")))
            self.assertEqual(bad["segments"], [])
            self.assertTrue(bad["warnings"])

    def test_xliff_2x_protection_code_data_metadata_and_missing_locale(self):
        for version, ns in [("2.0", NS2), ("2.1", NS2), ("2.2", NS22)]:
            with self.subTest(version=version):
                xml = f'''<xliff xmlns="{ns}" version="{version}" srcLang="en"><file id="f"><unit id="u">
<originalData><data id="d">&lt;CODE&gt;</data></originalData>
<segment><source>Open <mrk id="m" translate="no" type="term">YEEHE</mrk><ph id="p" dataRef="d"/></source></segment>
<segment state="final"><source>Signed off</source><target>完成</target></segment>
<ignorable><source>Layout</source></ignorable></unit></file></xliff>'''
                read = self.read(xml, targetLanguage="zh-Hans")
                row, = read["segments"]
                self.assertEqual(row["text"], "Open ⟦X1⟧⟦X2⟧")
                self.export(read, {row["id"]: "打开⟦X1⟧⟦X2⟧"}, targetLanguage="zh-Hans")
                root = etree.parse(str(self.output))
                self.assertEqual(root.getroot().get("trgLang"), "zh-Hans")
                self.assertEqual(root.xpath('string(//*[local-name()="target"]/*[local-name()="mrk"])'), "YEEHE")
                self.assertEqual(root.xpath('string(//*[local-name()="data"])'), "<CODE>")
                self.assertEqual(root.xpath('//*[local-name()="segment"]/@state'), ["translated", "final"])
                self.output.unlink()

    def test_reject_unsafe_writes(self):
        xml = xliff1('<trans-unit id="u"><source>one<x id="x"/>two<x id="y"/>.</source></trans-unit>')
        read = self.read(xml)
        row, = read["segments"]
        a, b = TOKEN.findall(row["text"])
        for values in [{}, {row["id"]: a+b}, {row["id"]: "translated"+a}, {row["id"]: b+"swap"+a},
                       {row["id"]: a+"duplicate"+a+b}, {row["id"]: "a"+a+b, "unknown": "extra"}]:
            with self.assertRaises(ValueError):
                self.export(read, values)
            self.assertFalse(self.output.exists())
        with self.assertRaises(ValueError):
            self.read(xml, targetLanguage="en-GB")
        read = self.read(xml)
        self.source.write_bytes(self.source.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            self.export(read, {row["id"]: "Valid "+a+b})
        read = self.read(xml)
        self.output.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.export(read, {row["id"]: "Valid "+a+b})
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_multifile_coordinates_do_not_collide(self):
        xml = xliff1('<trans-unit id="1"><source>领取</source></trans-unit>')
        file = xml[xml.index("<file "):xml.index("</file>")+7]
        xml = xml.replace("</xliff>", file.replace("领取","返回") + "</xliff>")
        rows = self.read(xml)
        self.assertEqual(len({r["id"] for r in rows["segments"]}), 2)
        self.export(rows, dict(zip([r["id"] for r in rows["segments"]], ["Claim","Back"])))
        self.assertEqual(etree.parse(str(self.output)).xpath('//*[local-name()="target"]/text()'), ["Claim","Back"])
        with self.assertRaisesRegex(ValueError, "多种语向"):
            self.read(xml.replace('target-language="en-US"', 'target-language="ja"', 1))

    def test_reject_unsupported_or_invalid_body(self):
        for xml in ['<xliff version="2.0"/>', xliff1("").replace("</xliff>", '<file/></xliff>'),
                    '<!DOCTYPE xliff [<!ENTITY a "word">]>' + xliff1("").split("?>", 1)[1]]:
            with self.assertRaises(ValueError):
                self.read(xml)


if __name__ == "__main__":
    unittest.main()
