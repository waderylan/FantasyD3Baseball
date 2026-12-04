"""Independent publisher-total reader for captured game-source audits.

This reader does not call the ingestion adapter or its numeric helpers.
"""
import re
from bs4 import BeautifulSoup


class TotalsAuditError(ValueError):
    pass


FIELDS = {
    'hitting': {'AB': 'ab', 'R': 'runs', 'H': 'hits', 'RBI': 'rbi', 'BB': 'bb', 'SO': 'so',
                '2B': 'doubles', '3B': 'triples', 'HR': 'hr', 'HBP': 'hbp', 'SB': 'sb', 'CS': 'cs'},
    'pitching': {'IP': 'outs', 'H': 'hits', 'R': 'runs', 'ER': 'er', 'BB': 'bb', 'SO': 'so', 'HR': 'hr'},
}


def published_totals(content):
    """Read only publisher totals cells; do not use adapter totals or helpers."""
    output = {'hitting': [], 'pitching': []}
    for table in BeautifulSoup(content, 'html.parser').find_all('table'):
        if table.caption and re.search(r'composite|season|cumulative', table.caption.get_text(), re.I):
            continue
        previous = table.find_previous(['h2', 'h3', 'h4'])
        if previous and re.search(r'composite|season|cumulative', previous.get_text(), re.I):
            continue
        heading = table.find('thead')
        if heading is None:
            continue
        rows = heading.find_all('tr')
        if not rows:
            continue
        headers = [cell.get_text(' ', strip=True).upper() for cell in rows[-1].find_all('th')]
        if {'AB', 'R', 'H', 'RBI', 'BB', 'SO'} <= set(headers):
            kind = 'hitting'
        elif {'IP', 'H', 'R', 'ER', 'BB', 'SO'} <= set(headers):
            kind = 'pitching'
        else:
            continue
        totals_rows = [row for row in table.find_all('tr')
                       if any(re.fullmatch(r'Totals?:?', cell.get_text(' ', strip=True), re.I)
                              for cell in row.find_all(['td', 'th'], recursive=False))]
        if len(totals_rows) != 1:
            raise TotalsAuditError('Expected one independently labeled totals row.')
        cells = totals_rows[0].find_all(['td', 'th'], recursive=False)
        if len(cells) != len(headers):
            labeled = totals_rows[0].find_all(['td', 'th'], attrs={'data-label': True})
            by_label = {cell['data-label'].upper(): cell for cell in labeled}
            expected_labels = set(headers[1:])
            blank_ip_wrapper = (len(cells) == 2 and len(headers) > 2 and headers[1] == 'IP'
                                and not ''.join(str(item) for item in cells[1].find_all(string=True, recursive=False)).strip()
                                and set(by_label) == set(headers[2:]))
            if blank_ip_wrapper:
                expected_labels.discard('IP')
            if (kind != 'pitching' or len(cells) != 2 or len(by_label) != len(labeled)
                    or expected_labels != set(by_label)):
                raise TotalsAuditError('Independent totals cells do not align with headers.')
            # Independently read known publisher data labels when an unclosed
            # empty IP cell wraps its following stat cells.
            values = {label: ''.join(str(item) for item in cell.find_all(string=True, recursive=False)).strip()
                      for label, cell in by_label.items()}
            if blank_ip_wrapper:
                values['IP'] = ''
        else:
            values = {column: cells[index].get_text(' ', strip=True) for index, column in enumerate(headers)}
        totals = {}
        for column, field in FIELDS[kind].items():
            if column not in headers:
                continue
            value = values[column]
            if column == 'IP':
                if not value:
                    continue
                match = re.fullmatch(r'(\d+)(?:\.([012]))?', value)
                if not match:
                    raise TotalsAuditError('Invalid published innings total.')
                totals[field] = int(match[1]) * 3 + int(match[2] or 0)
            else:
                if not re.fullmatch(r'\d+', value):
                    raise TotalsAuditError('Invalid published integer total.')
                totals[field] = int(value)
        output[kind].append(totals)
    return output


def compare_published_totals(content, parsed):
    totals = published_totals(content)
    for kind in ('hitting', 'pitching'):
        if len(totals[kind]) != len(parsed[kind]):
            raise TotalsAuditError(f'Independent {kind} totals table count differs from parsed teams.')
        remaining = list(totals[kind])
        for team, records in parsed[kind].items():
            candidates = [row for row in remaining
                          if all(sum(record[field] for record in records) == value for field, value in row.items())]
            if not candidates:
                raise TotalsAuditError(f'{team} {kind} player sums differ from independently read published totals.')
            remaining.remove(candidates[0])
    return totals

