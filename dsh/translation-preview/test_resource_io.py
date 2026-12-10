import codecs
from pathlib import Path
import tempfile
import unittest

from resource_io import run


class GettextTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.src = Path(directory.name, 'attachment')
        self.out = Path(directory.name, 'result.po')

    def read(self, data=None, name='game.po', **opts):
        if data is not None:
            self.src.write_bytes(data if isinstance(data,bytes) else data.encode())
        return run(dict(input=self.src,fileName=name,op='read',**opts))

    def export(self, result, translations, name='game.po', **opts):
        return run(dict(input=self.src,fileName=name,output=self.out,op='export',
                        expectedHash=result['hash'],translations=translations,**opts))

    def test_template_roundtrip_escapes_context_and_existing_bytes(self):
        text = ('#, fuzzy\nmsgid ""\nmsgstr ""\n"Language: \\n"\n'
                '"Content-Type: text/plain; charset=CHARSET\\n"\n'
                '"Plural-Forms: nplurals=INTEGER; plural=EXPRESSION;\\n"\n\n'
                '#. character name\n#: menu.c:10\n#, c-format\nmsgctxt "Menu"\n'
                'msgid ""\n"Hello, "\n"%s!\\n"\nmsgstr ""\n\n'
                'msgid "Existing"\nmsgstr "Keep  me"\n\n#~ msgid "Obsolete"\n#~ msgstr "Old"')
        raw = codecs.BOM_UTF8 + text.replace('\n','\r\n').encode()
        result = self.read(raw,'game.pot',targetLanguage='zh-CN')
        only, = result['segments']
        self.assertEqual((only['text'],only['context']),('Hello, %s!\n','Menu'))
        target = '你好，%s！\n"再见"\\'
        receipt = self.export(result,{only['id']:target},'game.pot',targetLanguage='zh-CN')
        self.assertEqual(receipt['written'],1)
        self.assertEqual(self.src.read_bytes(),raw)
        out = self.out.read_bytes()
        self.assertTrue(out.startswith(codecs.BOM_UTF8))
        self.assertNotIn(b'\n',out.replace(b'\r\n',b''))
        self.assertIn(b'Content-Type: text/plain; charset=UTF-8',out)
        self.assertNotIn(b'INTEGER',out)
        self.assertIn(b'#: menu.c:10',out)
        self.assertIn(b'#~ msgid "Obsolete"',out)
        reviewed = self.read(out,mode='review')
        self.assertEqual([r['target'] for r in reviewed['segments']],[target,'Keep  me'])
        self.assertEqual(reviewed['targetLanguage'],'zh_CN')

    def test_plural_fuzzy_and_source_extraction(self):
        text = ('#, fuzzy\nmsgid "Tentative"\nmsgstr ""\n\n'
                'msgid "%d dog"\nmsgid_plural "%d dogs"\nmsgstr[0] "chien"\nmsgstr[1] "chiens"\n\n'
                'msgid "<b>{hero}</b>"\nmsgstr ""\n\n#~ msgid "old"\n#~ msgstr ""')
        result = self.read(text)
        self.assertEqual(len(result['segments']),1)
        self.assertEqual(result['skipped'],{'fuzzyOrTranslated':1,'pluralEntries':1})
        self.assertTrue(result['warnings'])
        sources = self.read(mode='source')['segments']
        self.assertEqual([r['text'] for r in sources],['Tentative','%d dog','%d dogs','<b>{hero}</b>'])
        with self.assertRaisesRegex(ValueError,'初始化'):
            self.read(name='template.pot')
        row = result['segments'][0]
        self.export(result,{row['id']:'<b>{hero}</b> OK'},targetLanguage='en')
        self.assertIn('msgstr[0] "chien"\nmsgstr[1] "chiens"',self.out.read_text('utf-8'))

    def test_unsafe_exports_keep_original_and_never_overwrite(self):
        result=self.read('msgid "%s %d {hero}"\nmsgstr ""\n')
        key=result['segments'][0]['id']
        for bad in [{},{key:'%d %s {hero}'},{key:'%s %d'},{key:'%s %d {hero}','bogus':'x'}]:
            with self.assertRaises(ValueError):
                self.export(result,bad,targetLanguage='en')
            self.assertFalse(self.out.exists())
        self.out.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            self.export(result,{key:'Good %s %d {hero}'},targetLanguage='en')
        self.assertEqual(self.out.read_bytes(),b'keep')
        self.src.write_text('msgid "changed"\nmsgstr ""\n',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'源文件已变化'):
            self.export(result,{key:'%s %d {hero}'},targetLanguage='en')

    def test_declared_charset_and_language_conflict(self):
        text = ('msgid ""\nmsgstr "Content-Type: text/plain; charset=ISO-8859-1\\nLanguage: fr\\n"\n'
                'msgid "Café"\nmsgstr ""')
        result = self.read(text.encode('latin1'),targetLanguage='fr')
        with self.assertRaisesRegex(ValueError,'目标语言'):
            self.read(targetLanguage='es')
        self.export(result,{result['segments'][0]['id']:'Thé'},targetLanguage='fr')
        self.assertIn('msgstr "Thé"'.encode('latin1'),self.out.read_bytes())

    def test_bad_syntax_produces_visible_failure(self):
        for data in ['random file','msgid "one"',r'msgid "\x30"'+'\nmsgstr ""',
                     'msgid "one"\nmsgstr ""\nmsgid "one"\nmsgstr ""']:
            with self.assertRaises(ValueError):
                self.read(data)


if __name__ == '__main__':
    unittest.main()
