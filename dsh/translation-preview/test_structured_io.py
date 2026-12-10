import codecs
import hashlib
import io
from zipfile import ZipFile

from lxml import etree
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from structured_io import run


def read(path,name,**args):
    return run(dict(op='read',input=path,fileName=name,**args))


def write(path,name,output,state,translations,**args):
    return run(dict(op='export',input=path,fileName=name,output=output,
                    expectedHash=state['hash'],translations=translations,**args))


def pdf(*kinds):
    writer=PdfWriter()
    for kind in kinds:
        page=writer.add_blank_page(width=300,height=150)
        resources=DictionaryObject()
        content=DecodedStreamObject()
        if kind=='image':
            image=DecodedStreamObject()
            image.set_data(bytes([255,128,0]))
            image.update({NameObject('/Type'):NameObject('/XObject'),NameObject('/Subtype'):NameObject('/Image'),
                          NameObject('/Width'):NumberObject(1),NameObject('/Height'):NumberObject(1),
                          NameObject('/BitsPerComponent'):NumberObject(8),NameObject('/ColorSpace'):NameObject('/DeviceRGB')})
            resources[NameObject('/XObject')]=DictionaryObject({NameObject('/Im0'):writer._add_object(image)})
            content.set_data(b'q 50 0 0 50 10 10 cm /Im0 Do Q')
        elif kind=='text':
            font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),
                                   NameObject('/BaseFont'):NameObject('/Helvetica')})
            resources[NameObject('/Font')]=DictionaryObject({NameObject('/F1'):writer._add_object(font)})
            content.set_data(b'BT /F1 12 Tf 20 70 Td (Hello PDF) Tj ET')
        else:
            content.set_data(b'')
        page[NameObject('/Resources')]=resources
        page[NameObject('/Contents')]=writer._add_object(content)
    buf=io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_pdf_exports_page_text_handles_no_text_and_mixed_scan(tmp_path):
    src=tmp_path/'attachment'
    src.write_bytes(pdf('text','text'))
    state=read(src,'doc.pdf')
    assert [s['text'] for s in state['segments']]==['Hello PDF','Hello PDF']
    out=tmp_path/'translated.txt'
    receipt=write(src,'doc.pdf',out,state,{s['id']:v for s,v in zip(state['segments'],['第一页','第二页'])})
    assert receipt['written']==2
    assert out.read_bytes().decode()=='第一页\n\f\n第二页'
    assert hashlib.sha256(src.read_bytes()).hexdigest()==state['hash']
    for pages in [('blank',),('image',),('text','image')]:
        src.write_bytes(pdf(*pages))
        with pytest.raises(ValueError,match='OCR'):
            read(src,'doc.pdf')


def test_pptx_two_styled_runs_notes_and_package_integrity(tmp_path):
    pptx=pytest.importorskip('pptx')  # independent format producer and consumer for the smoke test
    from pptx.util import Inches
    src=tmp_path/'attachment'
    prs=pptx.Presentation()
    slide=prs.slides.add_slide(prs.slide_layouts[6])
    p=slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.paragraphs[0]
    first=p.add_run()
    first.text='Open '
    first.font.bold=True
    second=p.add_run()
    second.text='menu'
    second.font.italic=True
    slide.notes_slide.notes_text_frame.text='Speaker note'
    prs.save(str(src))
    state=read(src,'demo.pptx')
    texts={'Open':'打开','menu':'菜单','Speaker note':'讲者备注'}
    assert {r['text'] for r in state['segments']}==texts.keys()
    out=tmp_path/'translated.pptx'
    write(src,'demo.pptx',out,state,{r['id']:texts[r['text']] for r in state['segments']})
    result=pptx.Presentation(str(out))
    runs=result.slides[0].shapes[0].text_frame.paragraphs[0].runs
    assert [(r.text,r.font.bold,r.font.italic) for r in runs]==[('打开 ',True,None),('菜单',None,True)]
    assert result.slides[0].notes_slide.notes_text_frame.text=='讲者备注'
    with ZipFile(src) as before, ZipFile(out) as after:
        assert before.namelist()==after.namelist()
        changed={name for name in before.namelist() if before.read(name)!=after.read(name)}
        assert changed=={'ppt/slides/slide1.xml','ppt/notesSlides/notesSlide1.xml'}
    assert hashlib.sha256(src.read_bytes()).hexdigest()==state['hash']


def test_html_entities_attributes_hidden_and_unchanged_bytes(tmp_path):
    raw=codecs.BOM_UTF8+('''<!doctype html>
<!-- keep -->
<p title='Help &amp; tips'>Download &amp; play</p>
<img alt=Avatar src="keep.png" data-x='other title="NOT a label"'>
<script>var code = "stay";</script><span translate="no">Locked</span>''').encode()
    src,out=tmp_path/'attachment', tmp_path/'site.html'
    src.write_bytes(raw)
    state=read(src,'page.html')
    expected={'Help & tips':'<guide> & "info"','Download & play':'下载 & <玩>', 'Avatar':'A "B" & C'}
    assert {r['text'] for r in state['segments']}==expected.keys()
    write(src,'page.html',out,state,{r['id']:expected[r['text']] for r in state['segments']})
    actual=out.read_bytes()
    assert actual.startswith(codecs.BOM_UTF8)
    assert b'<!-- keep -->' in actual and b'''data-x='other title="NOT a label"' '''.rstrip() in actual
    doc=etree.HTML(actual.decode('utf-8-sig'))
    assert doc.find('.//p').get('title')==expected['Help & tips']
    assert doc.find('.//p').text==expected['Download & play']
    assert doc.find('.//img').get('alt')==expected['Avatar']
    assert doc.find('.//script').text=='var code = "stay";'
    assert doc.find('.//span').text=='Locked'
    assert src.read_bytes()==raw


def test_xml_requires_explicit_fields_and_preserves_unselected_nodes(tmp_path):
    src,out=tmp_path/'attachment',tmp_path/'result.xml'
    raw=b'<root name="keep"><button uid="X">Play</button><id>retain</id><!--note--></root>'
    src.write_bytes(raw)
    choices=read(src,'ui.xml')
    assert choices['state']=='needs_selection'
    assert {f['path'] for f in choices['fields']}=={'/root/button','/root/id'}
    fields=['/root/button']
    state=read(src,'ui.xml',fields=fields)
    item,=state['segments']
    assert item['text']=='Play'
    write(src,'ui.xml',out,state,{item['id']:'A < B & C'},fields=fields)
    root=etree.parse(str(out))
    assert root.find('button').text=='A < B & C' and root.find('button').get('uid')=='X'
    assert root.find('id').text=='retain' and root.xpath('string(//comment())')=='note'
    assert src.read_bytes()==raw
    with pytest.raises(ValueError):
        read(src,'ui.xml',fields=['/absent'])


def test_android_locks_and_hash_or_bad_segments_prevent_publish(tmp_path):
    src=tmp_path/'strings.xml'
    raw=b'<resources><string name="label">Play</string><string translatable="false">Locked</string><string-array name="arr"><item>First</item></string-array><color name="bg">#fff</color></resources>'
    src.write_bytes(raw)
    out=tmp_path/'translated.xml'
    state=read(src,'strings.xml')
    assert [r['text'] for r in state['segments']]==['Play','First']
    expected={r['id']:t for r,t in zip(state['segments'],['开始','第一项'])}
    with pytest.raises(ValueError):
        write(src,'strings.xml',out,state,{})
    assert not out.exists()
    src.write_bytes(raw.replace(b'#fff',b'#000'))
    with pytest.raises(ValueError,match='变化'):
        write(src,'strings.xml',out,state,expected)
    assert not out.exists()
    src.write_bytes(raw)
    write(src,'strings.xml',out,state,expected)
    tree=etree.parse(str(out))
    assert tree.find('string-array/item').text=='第一项'
    assert tree.find("string[@translatable='false']").text=='Locked'
    assert tree.find('color').text=='#fff' and src.read_bytes()==raw
    done=out.read_bytes()
    with pytest.raises((ValueError,FileExistsError)):
        write(src,'strings.xml',out,state,expected)
    assert out.read_bytes()==done
