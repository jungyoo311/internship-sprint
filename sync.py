"""Export only numeric aggregates from the internship workbook."""
from collections import Counter
from datetime import date, timedelta
import json
import os
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from io import BytesIO

START = date(2026, 12, 28)
DAYS = 35


def rows(book, name, strings):
    sheets = book('xl/workbook.xml').find('sheets')
    sheet = next(s for s in sheets if s.get('name') == name)
    rel = next(v for k, v in sheet.attrib.items() if k.endswith('}id'))
    target = next(r.get('Target') for r in book('xl/_rels/workbook.xml.rels') if r.get('Id') == rel)
    path = target.lstrip('/') if target.startswith('/') else 'xl/' + target
    for row in book(path).find('sheetData'):
        values = {}
        for cell in row:
            key = cell.get('r').rstrip('0123456789')
            value = cell.findtext('v', '').strip()
            if cell.get('t') == 's':
                value = strings[int(value)]
            elif cell.get('t') == 'inlineStr':
                value = ''.join(cell.find('is').itertext())
            values[key] = value.strip()
        yield values


def application_date(value):
    if not value:
        return None
    try:
        return date(1899, 12, 30) + timedelta(days=int(float(value)))
    except ValueError:
        return date.fromisoformat(value[:10])


def aggregate(data):
    with ZipFile(BytesIO(data)) as archive:
        def read_xml(path):
            root = ET.fromstring(archive.read(path))
            for node in root.iter():
                node.tag = node.tag.split('}')[-1]
            return root

        strings = [''.join(s.itertext()) for s in read_xml('xl/sharedStrings.xml')]
        apps = rows(read_xml, 'Applications', strings)
        header = next(apps)
        if header.get('A') != '지원일' or header.get('C') != '회사명' or header.get('D') != '현재 단계':
            raise ValueError('Unexpected application columns')
        dates = Counter()
        stages = Counter()
        responding = set()
        rejected = 0
        for row in apps:
            if row.get('C') and row.get('D'):
                dates[application_date(row.get('A'))] += 1
                stages[row['D']] += 1
                # Company-confirmed outcomes are a lower bound on inbound contacts.
                if (row.get('J') == '회신' or row['D'] == '오퍼'
                        or any(row.get(col) in ('O', 'X') for col in 'EFGHI')):
                    responding.add(row['C'].casefold())
                if row.get('E') == 'X':
                    rejected += 1
        sheet_names = {s.get('name') for s in read_xml('xl/workbook.xml').find('sheets')}
        sent = set()
        if 'LinkedIn 리크루터' in sheet_names:
            for row in rows(read_xml, 'LinkedIn 리크루터', strings):
                if row.get('B') and row.get('K') == '발송 완료':
                    sent.add((row.get('A', '').casefold(), row['B'].casefold()))
        candidate_tab = 'candidates' if 'candidates' in sheet_names else 'Summer 2027 지원 후보'
        candidates = rows(read_xml, candidate_tab, strings)
        header = next(r for r in candidates if r.get('I') == '지원 상태')
        if header.get('D') != '회사':
            raise ValueError('Unexpected candidate columns')
        pending = sum(1 for r in candidates if r.get('D') and '미제출' in r.get('I', ''))
        return {
            'applications': sum(dates.values()),
            'contacts': len(sent) if sent else None,
            'responding_companies': len(responding),
            'rejections': rejected,
            'interviews': sum(count for stage, count in stages.items() if stage.endswith('면접')),
            'offers': stages['오퍼'],
            'undated': dates[None],
            'pending': pending,
            'daily': [dates[START + timedelta(days=i)] for i in range(DAYS)]
        }


if __name__ == '__main__':
    try:
        with urlopen(os.environ['SPRINT_SHEET_URL'], timeout=40) as response:
            result = aggregate(response.read())
    except Exception as error:
        raise SystemExit('Workbook refresh failed: ' + type(error).__name__) from None
    Path('progress.json').write_text(json.dumps(result, indent=2) + '\n')
