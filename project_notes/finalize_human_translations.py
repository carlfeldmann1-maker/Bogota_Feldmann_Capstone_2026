"""Preserve the original XLSX package while adding artifact-authored translations."""
from copy import deepcopy
import csv
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
source=ROOT/'outputs/Bogota_Human_Data_Collection.xlsx'
candidate=ROOT/'tmp/human_translation/translated.xlsx'
output=ROOT/'tmp/human_translation/translated_preserved.xlsx'
ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
q=lambda name:f'{{{ns}}}{name}'
old=load_workbook(source);new=load_workbook(candidate)
a=old['Human Narratives'];b=new['Human Narratives']
assert [c.value for c in a[1]][:9]==[c.value for c in b[1]][:9]
assert b['J1'].value=='description_en'
for row in a:
    for cell in row:
        assert cell.value==b[cell.coordinate].value
translations=[b['J2'].value,b['J3'].value]
assert all('Bogot\u00e1' in text and 'Bogot?' not in text for text in translations)
with ZipFile(source) as package:
    sheet=etree.fromstring(package.read('xl/worksheets/sheet1.xml'))
    styles=etree.fromstring(package.read('xl/styles.xml'))
    table=etree.fromstring(package.read('xl/tables/table1.xml'))
    xfs=styles.find(q('cellXfs'))
    top_styles={}
    for r in [2,3]:
        style=deepcopy(xfs[a.cell(r,8).style_id])
        alignment=style.find(q('alignment'))
        if alignment is None:alignment=etree.SubElement(style,q('alignment'))
        alignment.set('vertical','top');alignment.set('wrapText','1')
        top_styles[r]=len(xfs);xfs.append(style)
    xfs.set('count',str(len(xfs)))
    dimension=sheet.find(q('dimension'));dimension.set('ref','A1:J100')
    columns=sheet.find(q('cols'))
    etree.SubElement(columns,q('col'),min='10',max='10',width='80',customWidth='1')
    for row in sheet.find(q('sheetData')):
        r=int(row.get('r'))
        if r>15:continue
        if r in [2,3]:row.set('ht','100' if r==2 else '132');row.set('customHeight','1')
        cell=etree.SubElement(row,q('c'),r=f'J{r}',s=str(top_styles.get(r,a.cell(r,8).style_id)))
        if r<=3:
            cell.set('t','inlineStr')
            text=etree.SubElement(etree.SubElement(cell,q('is')),q('t'))
            text.text='description_en' if r==1 else translations[r-2]
    table.set('ref','A1:J15')
    if table.find(q('autoFilter')) is not None:table.find(q('autoFilter')).set('ref','A1:J15')
    table_columns=table.find(q('tableColumns'))
    etree.SubElement(table_columns,q('tableColumn'),id=str(max(int(c.get('id')) for c in table_columns)+1),name='description_en')
    table_columns.set('count',str(len(table_columns)))
    updates={'xl/worksheets/sheet1.xml':etree.tostring(sheet,encoding='utf-8'),
             'xl/styles.xml':etree.tostring(styles,encoding='utf-8'),
             'xl/tables/table1.xml':etree.tostring(table,encoding='utf-8')}
    with ZipFile(output,'w') as target:
        for info in package.infolist():target.writestr(info,updates.get(info.filename,package.read(info.filename)))
old.close();new.close()
verified=load_workbook(output);original=load_workbook(source)
v=verified['Human Narratives'];o=original['Human Narratives']
assert v.freeze_panes==o.freeze_panes
assert [(str(d.sqref),d.formula1) for d in v.data_validations.dataValidation]==[(str(d.sqref),d.formula1) for d in o.data_validations.dataValidation]
assert v.tables['HumanNarratives'].ref=='A1:J15'
for row in o:
    for cell in row:
        check=v[cell.coordinate]
        assert check.value==cell.value and check._style==cell._style
assert [v.cell(r,10).value for r in [2,3]]==translations
verified.close();original.close()
print('Verified preservation of original cells/styles, freeze panes and validations; table extended to J.')
