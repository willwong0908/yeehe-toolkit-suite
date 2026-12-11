import codecs
import csv
import hashlib
import io

import pytest

from delimited_io import read_delimited
from memoq_export import export
from table_input import inspect


def plan(source, file_name, header, target=2):
    layout = {'sourceCol':1, 'sourceLanguage':'zh-CN', 'targets':[{'column':target, 'language':'en'}],
              'headerRow':header, 'dataStartRow':header+1}
    scope = {'sourceLanguages':['zh-CN'], 'targetLanguages':['en']}
    query = {'fileName':file_name, 'bulk':True, 'scope':scope, 'columnHints':{'table':layout}}
    data, = inspect(source,query)
    return query, [dict(sheet='table',**row) for row in data['pending']]


@pytest.mark.parametrize('name,delimiter,codec,bom', [
    ('UI.csv',',','utf-8',codecs.BOM_UTF8),('UI.tsv','\t','utf-16-le',codecs.BOM_UTF16_LE),
    ('UI.csv',';','utf-8',b''), ('UI.psv','|','utf-8',b''), ('UI.csv',';','utf-16-le',codecs.BOM_UTF16_LE),
])
def test_detect_preview_fill_and_reparse(tmp_path,name,delimiter,codec,bom):
    src, out = tmp_path/'attachment', tmp_path/name
    source_cell = '第一行\r\n第二行，含"引号"'
    translated = 'Line 1\r\nLine 2, with "quotes"'
    samples = [['中文','英语','备注'],[source_cell,'','保留'],['已译','Keep me','x'],['最后一行','','']]
    text = io.StringIO(newline='')
    csv.writer(text,delimiter=delimiter,lineterminator='\r\n').writerows(samples)
    raw = bom + text.getvalue().removesuffix('\r\n').encode(codec)
    src.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    query, items = plan(src,name,1)
    assert [(r['excelRow'],r['source']) for r in items] == [(2, source_cell),(4,'最后一行')]
    preview, = inspect(src,{'fileName':name,'physical':True})
    assert preview['rows'] == samples
    payload = dict(query, rows=[{**item,'translation':v} for item,v in zip(items,[translated,'Final'])],
                   expected=items, expectedHash=digest)
    receipt = export(src,out,payload)
    assert receipt['written'] == 2 and receipt['preserved'] == []
    records, got_codec, got_bom, got_delimiter = read_delimited(out,name)
    assert (got_codec,got_bom,got_delimiter) == (codec,bom,delimiter)
    assert [row for row,_ in records] == [samples[0],[source_cell,translated,'保留'],samples[2],['最后一行','Final','']]
    assert hashlib.sha256(src.read_bytes()).hexdigest() == digest
    assert not records[-1][1].endswith('\n')


def test_headerless_first_row_and_new_target(tmp_path):
    src=tmp_path/'attachment'
    src.write_bytes('这是第一条\n这是第二条'.encode())
    query, pending = plan(src,'test.csv',0)
    assert [(r['excelRow'],r['targetCol']) for r in pending] == [(1,2),(2,2)]
    out = tmp_path/'out.csv'
    receipt = export(src,out,dict(query,rows=[{**r,'translation':v} for r,v in zip(pending,['First','Second'])],expected=pending))
    assert receipt['written']==2
    assert out.read_bytes()=='这是第一条,First\n这是第二条,Second'.encode()


def test_utf16_semicolon_quoted_last_column_matches_shared_preview(tmp_path):
    src, out = tmp_path/'ChatAttachment', tmp_path/'result.csv'
    raw = 'ID;原文\r\n1;"长\r\n文本"\r\n2;短句\r\n'.encode('utf-16')
    src.write_bytes(raw)
    from term_extractor_app.excel_streaming import delimited_table_rows
    with delimited_table_rows(src, 'actual.csv') as (rows, _, _):
        assert list(rows) == [['ID','原文'],['1','长\r\n文本'],['2','短句']]
    layout = dict(headerRow=1, dataStartRow=2, sourceCol=2, sourceLanguage='中文',
                  targets=[dict(column=3, language='英语')])
    query = dict(fileName='actual.csv', bulk=True, columnHints={'table':layout},
                 scope=dict(sourceLanguages=['中文'],targetLanguages=['英语']))
    sheet, = inspect(src, query)
    data = [dict(sheet='table',**r) for r in sheet['pending']]
    assert [r['source'] for r in data] == ['长\r\n文本','短句']
    assert export(src,out,dict(query,rows=[{**r,'translation':'Result'} for r in data],expected=data))['written']==2
    assert [row for row,_ in read_delimited(out,'actual.csv')[0]] == [
        ['ID','原文','英语'],['1','长\r\n文本','Result'],['2','短句','Result']]
    assert src.read_bytes()==raw


def test_existing_target_mismatch_and_existing_output_fail_closed(tmp_path):
    src, out = tmp_path/'attachment', tmp_path/'out.tsv'
    raw='中文\t英语\n新\t\n已有\tOriginal\n'.encode()
    src.write_bytes(raw)
    query, pending=plan(src,'test.tsv',1)
    extra={'sheet':'table','excelRow':3,'sourceCol':1,'targetCol':2,'source':'已有','translation':'do not overwrite'}
    row={**pending[0],'translation':'New'}
    for bad in [dict(query,rows=[{**row,'source':'旧'}]),dict(query,rows=[row,row]),
                dict(query,rows=[row],expected=[row,extra])]:
        with pytest.raises(ValueError):
            export(src,out,bad)
        assert not out.exists()
    receipt=export(src,out,dict(query,rows=[row,extra],expected=[row,extra]))
    assert receipt=={'written':1,'preserved':['table!B3']}
    assert out.read_text('utf-8').endswith('已有\tOriginal\n')
    published=out.read_bytes()
    with pytest.raises((FileExistsError,ValueError)):
        export(src,out,dict(query,rows=[row]))
    assert out.read_bytes()==published and src.read_bytes()==raw


def test_hash_guards_source_changes_outside_selected_cells(tmp_path):
    src, out = tmp_path/'attachment', tmp_path/'out.csv'
    raw='中文,英语,备注\n确定,,原备注\n'.encode()
    src.write_bytes(raw)
    query, pending=plan(src,'test.csv',1)
    src.write_bytes(raw.replace('原备注'.encode(),'已编辑备注'.encode()))
    with pytest.raises(ValueError):
        export(src,out,dict(query,rows=[{**pending[0],'translation':'Confirm'}],expectedHash=hashlib.sha256(raw).hexdigest()))
    assert not out.exists()
