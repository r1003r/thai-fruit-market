"""Northern Thai fruit price viewer. Run: streamlit run webapp.py"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlencode
import json, re, sqlite3, base64, html, time
from concurrent.futures import ThreadPoolExecutor
import requests
from bs4 import BeautifulSoup

FRUITS = {'망고':'มะม่วง','오렌지·감귤':'ส้ม','람야이(용안)':'ลำไย','파파야':'มะละกอ','두리안':'ทุเรียน','아보카도':'อะโวคาโด'}
REGIONS = ['치앙마이','치앙다오','치앙라이']
NABC_CM = 'https://nabc.go.th/province/เชียงใหม่'
NABC_CR = 'https://nabc.go.th/province/เชียงราย'
FARM_PLUS = 'https://farmgateprice.nabc.go.th'
FARM_PROVINCES = {'치앙마이': 'เชียงใหม่', '치앙라이': 'เชียงราย'}
MARKET = 'https://www.taladlanmuang.com/product/'
MANGO_NEWS = 'https://radiochiangmai.prd.go.th/th/content/article/detail/id/57/iid/502730'
OLD_MARKET = 'https://www.taladlanmuang.com/index.php/'
CHECK_BASE = 'https://checkraka.app/price/'
DB = Path(__file__).with_name('fruit_history.sqlite3')
REFRESH_INTERVAL = timedelta(minutes=30)
KEYS = ['date','region','market','fruit','variety','grade','kind','low','high','source','url']

def row(d,region,market,fruit,variety,grade,kind,low,high,source,url):
    return dict(zip(KEYS,[d,region,market,fruit,variety,grade,kind,float(low),float(high),source,url]))

SEED = [
 row('2026-05-13','치앙다오','핑콩 수출 매입점','망고','남독마이 시통','A','산지 매입가',35,35,'치앙마이 정부 방송',MANGO_NEWS),
 row('2026-05-13','치앙마이','프라오 수출 매입','망고','고품질 망고','미표기','산지 매입가',40,40,'치앙마이 정부 방송',MANGO_NEWS),
 row('2026-11-02','치앙라이','란므앙 시장','망고','แก้วขมิ้นดิบ (생망고)','미표기','도매 게시가',30,35,'란므앙 시장 공식',OLD_MARKET),
 row('2026-11-27','치앙라이','란므앙 시장','람야이(용안)','ลำไย','미표기','민간 도매 참고가',32.5,32.5,'CheckRaka',CHECK_BASE+'longan-today/taladlanmuang/'),
 row('2026-10-28','치앙라이','란므앙 시장','오렌지·감귤','ส้มเขียวหวาน (감귤)','미표기','민간 도매 참고가',27.5,27.5,'CheckRaka',CHECK_BASE+'orange-today/taladlanmuang/'),
 row('2026-09-12','치앙라이','란므앙 시장','파파야','มะละกอ','미표기','민간 도매 참고가',22.5,22.5,'CheckRaka',CHECK_BASE+'papaya-today/taladlanmuang/'),
 row('2026-09-07','치앙마이','주 단위 집계','오렌지·감귤','ส้มเขียวหวานสายน้ำผึ้ง','รอง','산지 주간 참고가',60,60,'NABC/OAE',NABC_CM),
 row('2026-08-24','치앙라이','주 단위 집계','람야이(용안)','ลำไยร่วง','A','산지 주간 참고가',14,14,'NABC/OAE',NABC_CR),
]

def today_th(): return datetime.now(ZoneInfo('Asia/Bangkok')).date()

def identify(name):
    if any(term in name for term in ('แช่แข็ง', 'อบแห้ง', 'น้ำผลไม้', 'กวน', 'กระป๋อง')): return None
    if 'ทุเรียน' in name: return '두리안'
    if 'อะโวคาโด' in name or 'อโวคาโด' in name: return '아보카도'
    for item, (_, thai_name) in EXTRA_FRUITS.items():
        if thai_name in name:
            return item
    if 'มะม่วง' in name: return '망고'
    if 'ลำไย' in name: return '람야이(용안)'
    if 'มะละกอ' in name: return '파파야'
    if 'ส้ม' in name and not any(x in name for x in ('ส้มโอ','ส้มตำ','ส้มสายชู')): return '오렌지·감귤'
    return None

def parse_market(html, fruit, url, source):
    soup=BeautifulSoup(html,'html.parser')
    region, market, kind = source
    result = []
    for table in soup.select('table'):
        footer = table.find_next(['p', 'h2', 'h3', 'table'])
        if not footer or footer.name != 'p':
            continue
        match = re.match(r'^ข้อมูล\s*ณ\s*วันที่\s*(\d{4}-\d{2}-\d{2})\b',
                         footer.get_text(' ', strip=True))
        if not match or not (dated := source_date(match[1])):
            continue
        for tr in table.select('tr'):
            cells = [cell.get_text(' ', strip=True) for cell in tr.select('td')]
            if len(cells) < 2:
                continue
            item = VEGETABLES.get(cells[0], cells[0]) if fruit is None else fruit
            if fruit is not None and identify(cells[0]) != fruit:
                continue
            amount = re.fullmatch(r'([\d,.]+)(?:\s*[–—-]\s*([\d,.]+))?\s*บาท\s*/\s*(?:กก\.?|กิโลกรัม)', cells[1])
            if not amount:
                continue
            low = positive_price(amount[1])
            high = positive_price(amount[2] or amount[1])
            if low and high and low <= high:
                result.append(row(dated, region, market, item, cells[0], '미표기',
                                  kind, low, high, 'CheckRaka', url))
    return result


def fetch_fruit(item):
    fruit, slug, market_slug = item
    url = CHECK_BASE + slug + '-today/' + market_slug + '/'
    return parse_market(fetch_source(url).text, fruit, url, CHECK_MARKETS[market_slug])


VEGETABLES = {
    'มะเขือเทศ': '토마토', 'แตงกวา': '오이', 'แครอท': '당근',
    'ฟักทอง': '호박', 'มันฝรั่ง': '감자', 'ข้าวโพดหวาน': '단옥수수',
    'กะหล่ำปลี': '양배추', 'ผักกาดขาว': '배추', 'ขิง': '생강',
    'ผักชี': '고수', 'ถั่วฝักยาว': '롱빈', 'กระเจี๊ยบเขียว': '오크라',
    'บล็อคโคลี่': '브로콜리', 'ดอกกะหล่ำ': '콜리플라워',
}
EXTRA_FRUITS = {
    '수박': ('watermelon', 'แตงโม'),
    '파인애플': ('pineapple', 'สับปะรด'),
    '포멜로': ('pomelo', 'ส้มโอ'), '칸탈루프': ('cantaloupe', 'แคนตาลูป'),
}


def fetch_vegetables(market_slug):
    url = CHECK_BASE + 'vegetable-today/' + market_slug + '/'
    return parse_market(fetch_source(url).text, None, url, CHECK_MARKETS[market_slug])


MAJOR_FRUITS = {
    '망고': ('mango', 'มะม่วง'),
    '람야이(용안)': ('longan', 'ลำไย'),
    '오렌지·감귤': ('orange', 'ส้ม'),
    '파파야': ('papaya', 'มะละกอ'),
    '두리안': ('durian', 'ทุเรียน'),
    '아보카도': ('avocado', 'อะโวคาโด'),
}
MOC_API = 'https://dataapi.moc.go.th/'
MOC_DOC = 'https://data.moc.go.th/OpenData/GISProductPrice'
BANGKOK = '방콕 참고'
ONLINE = '온라인 참고'
CENTRAL = '중부 시장 참고'
CHECK_MARKETS = {
    'taladlanmuang': ('치앙라이', '란므앙 시장', '민간 도매 참고가'),
    'talaadthai': (CENTRAL, 'Talad Thai', '민간 도매 참고가'),
    'simummuang': (CENTRAL, 'Si Mum Mueang', '민간 도매 참고가'),
    'makro': (ONLINE, 'Makro PRO', '소매 회원 참고가'),
}

THAI_MONTHS = ('ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.',
               'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.')
THAI_DATE = r'(\d{1,2})\s*(' + '|'.join(map(re.escape, THAI_MONTHS)) + r')\s*(\d{4}|\d{2})'


def source_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    if parsed <= today_th():
        return parsed.isoformat()
    return None


def thai_source_date(match):
    day, month, year = match.groups()
    year = int(year)
    if year < 100:
        year += 2500
    try:
        return source_date(date(year - 543, THAI_MONTHS.index(month) + 1, int(day)).isoformat())
    except ValueError:
        return None


def positive_price(value):
    try:
        amount = float(str(value).replace(',', ''))
    except ValueError:
        return None
    return amount if 0 < amount < float('inf') else None


def is_per_kg(unit):
    return bool(re.fullmatch(r'(?:บาท\s*(?:ต่อ|/)\s*)?(?:กิโลกรัม|กก\.?|kgs?\.?|kilograms?)',
                             str(unit).strip(), flags=re.I))


def parse_province(document, region, url):
    soup = BeautifulSoup(document, 'html.parser')
    result = []

    def add(name, amount, dated):
        fruit = identify(name)
        if not fruit or not amount or not dated:
            return
        name = name.strip()
        grade = '미표기'
        grade_match = re.search(r'\s+(?:เกรด\s+([A-Z]+)|(คละ|รอง))$', name)
        if grade_match:
            grade = {'คละ': '혼합'}.get(grade_match.group(2), grade_match.group(1) or grade_match.group(2))
            name = name[:grade_match.start()]
        result.append(row(dated, region, '주 단위 집계', fruit, name, grade,
                          '산지 주간 참고가', amount, amount, 'NABC/OAE', url))

    for heading in soup.find_all(['h2', 'h3']):
        title = heading.get_text(' ', strip=True)
        if title.startswith('ราคาที่เกษตรกรขายได้'):
            for element in heading.find_all_next(['p', 'table', 'h2', 'h3']):
                if element.name in ('h2', 'h3'):
                    break
                if element.name != 'table':
                    continue
                context = element.find_previous('p')
                period = re.search(r'^\s*\d{1,2}(?:\s*[ก-๙.]+)?\s*[–—-]\s*' + THAI_DATE,
                                   context.get_text(' ', strip=True) if context else '')
                if period:
                    for tr in element.select('tbody tr') or element.select('tr'):
                        cells = tr.find_all('td', recursive=False)
                        if len(cells) >= 2:
                            name = cells[0].get_text(' ', strip=True)
                            if re.search(r'บาท\s*ต่อ\s*กิโลกรัม$', name):
                                add(re.sub(r'\s*บาท\s*ต่อ\s*กิโลกรัม$', '', name),
                                    positive_price(cells[1].get_text(' ', strip=True)),
                                    thai_source_date(period))
                break
        if title.startswith('นอกฤดู'):
            for element in heading.find_all_next(['li', 'h2', 'h3']):
                if element.name in ('h2', 'h3'):
                    break
                item = element.get_text(' ', strip=True)
                match = re.fullmatch(r'(.+?)\s*(\d[\d,]*\.\d{2})\s*บาท\s*ต่อ\s*กิโลกรัม\s*·\s*(.+)', item)
                if match and (dated := re.fullmatch(THAI_DATE, match[3])):
                    add(match[1], positive_price(match[2]), thai_source_date(dated))
    return result


def fetch_source(url, params=None):
    response = requests.get(url, params=params, timeout=(4, 8),
                            headers={'User-Agent': 'NorthernThaiFruitPriceViewer/1.0'})
    response.raise_for_status()
    return response


def farm_plus_data(endpoint, params=None):
    payload = fetch_source(f'{FARM_PLUS}/api/v1/public/{endpoint}', params).json()
    if not isinstance(payload, dict) or payload.get('success') is not True:
        raise ValueError('Unexpected Farm Plus response')
    return payload['data']


def farm_plus_week():
    weeks = farm_plus_data('weeks')
    dates = [source_date(str(entry.get('date_end', ''))[:10]) for entry in weeks]
    return max((dated for dated in dates if dated), default=None)


def fetch_province(item):
    region, week = item
    if not week:
        return []
    province = FARM_PROVINCES[region]
    result = []
    page = 1
    while True:
        payload = farm_plus_data('price-by-product-province', {
            'province': province, 'week': week, 'page': page, 'page_size': 250,
        })
        for entry in payload['data']:
            name = entry.get('product_fullname', '')
            if not isinstance(name, str):
                continue
            fruit = identify(name)
            dated = source_date(str(entry.get('create_at', ''))[:10])
            amount = positive_price(entry.get('avg_price'))
            if (fruit not in FRUITS or dated != week or not amount
                    or entry.get('province_name') != province or not is_per_kg(entry.get('unit_name'))):
                continue
            grade_match = re.search(r'\s+(?:เกรด\s+([A-Z]+)|(คละ|รอง|เล็ก|ใหญ่))$', name)
            variety, grade = name, '미표기'
            if grade_match:
                variety = name[:grade_match.start()]
                grade = grade_match[1] or grade_match[2]
                if grade == 'คละ':
                    grade = '혼합'
            link = f'{FARM_PLUS}/map?' + urlencode({'product': name})
            result.append(row(week, region, '주 단위 집계', fruit, variety, grade,
                              '산지 주간 참고가', amount, amount, 'NABC/OAE', link))
        if page >= int(payload['pagination']['total_pages']):
            return result
        page += 1


def province_tasks(regions):
    try:
        week = farm_plus_week()
    except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError):
        return [], [('Farm Plus', '조회 불가')]
    return [(f'Farm Plus · {region}', fetch_province, (region, week)) for region in regions], []


def fetch_moc(item):
    fruit, keyword = item
    catalog = fetch_source(MOC_API + 'gis-products', {'keyword': keyword, 'sell_type': 'retail'}).json()
    if not isinstance(catalog, list):
        raise ValueError('Unexpected MOC product list')
    now = today_th()
    records = []
    seen = set()
    for product in catalog:
        name = product.get('product_name', '')
        if not isinstance(name, str) or identify(name) != fruit or not is_per_kg(product.get('unit')):
            continue
        if product.get('sell_type') not in (None, 'retail', 'ขายปลีก'):
            continue
        code = product.get('product_id')
        if not code or code in seen or len(seen) >= 8:
            continue
        seen.add(code)
        try:
            payload = fetch_source(MOC_API + 'gis-product-price', {
                'product_id': code, 'from_date': (now - timedelta(days=30)).isoformat(),
                'to_date': now.isoformat(),
            }).json()
            if not isinstance(payload, dict) or payload.get('product_id') != code or not is_per_kg(payload.get('unit')):
                continue
            for entry in payload.get('price_list') or []:
                dated = source_date(entry.get('date'))
                low = positive_price(entry.get('price_min'))
                high = positive_price(entry.get('price_max'))
                if dated and low and high and low <= high:
                    records.append(row(dated, BANGKOK, 'DIT 방콕 조사', fruit, name, '미표기',
                                       '소매 조사 참고가', low, high, 'MOC/DIT', MOC_DOC))
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            continue
    return latest(records)


def collect_source(task):
    label, fetch, item = task
    try:
        data = fetch(item)
        return data, (label, len(data))
    except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
        return [], (label, type(exc).__name__)


def accepted_updates(incoming, existing):
    newest = {record_key(r)[1:]: r['date'] for r in latest(
        r for r in existing if source_date(r.get('date'))
    )}
    return [r for r in latest(r for r in incoming if source_date(r.get('date')))
            if r['date'] >= newest.get(record_key(r)[1:], '')]


def record_key(r):
    return tuple(r[k] for k in ('date','region','market','fruit','variety','grade','kind','source'))

def merge_records(*batches):
    return list({record_key(r):r for batch in batches for r in batch}.values())

def store(records, path=DB, seeds=()):
    with sqlite3.connect(path,timeout=10) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS prices (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        conn.execute('BEGIN IMMEDIATE')
        for r in seeds:
            key = json.dumps(record_key(r), ensure_ascii=False)
            conn.execute('INSERT OR IGNORE INTO prices VALUES (?,?)',
                         (key, json.dumps(r, ensure_ascii=False)))
        existing = [json.loads(saved[0]) for saved in conn.execute('SELECT payload FROM prices')]
        updates = accepted_updates(records, existing)
        for r in updates:
            key = json.dumps(record_key(r), ensure_ascii=False)
            conn.execute('INSERT OR REPLACE INTO prices VALUES (?,?)',
                         (key, json.dumps(r, ensure_ascii=False)))
        return merge_records(existing, updates)


def filtered(records, regions, fruits, kinds, start, end):
    return sorted([r for r in records if r['region'] in regions and r['fruit'] in fruits and (not kinds or r['kind'] in kinds) and start<=date.fromisoformat(r['date'])<=end],key=lambda r:(r['date'],r['fruit']),reverse=True)

def latest(records):
    groups={}
    for r in records:
        key=tuple(r[k] for k in ('region','market','fruit','variety','grade','kind','source'))
        if key not in groups or r['date']>groups[key]['date']: groups[key]=r
    return sorted(groups.values(),key=lambda r:(r['date'],r['fruit']),reverse=True)

def home_latest(records, region, fruit):
    return latest([r for r in records if r['region']==region and r['fruit']==fruit and date.fromisoformat(r['date'])<=today_th()])

def price(r): return f"{r['low']:g}" if r['low']==r['high'] else f"{r['low']:g}–{r['high']:g}"

# V2: image-first mobile interface; no external image services required.
REGION_TH={ONLINE:'ออนไลน์ (อ้างอิง)',CENTRAL:'ตลาดภาคกลาง (อ้างอิง)',BANGKOK:'กรุงเทพฯ (อ้างอิง)','치앙마이':'เชียงใหม่','치앙다오':'เชียงดาว','치앙라이':'เชียงราย'}
KIND_TH={'소매 회원 참고가':'ราคาอ้างอิงสำหรับสมาชิก','소매 조사 참고가':'ราคาอ้างอิงจากการสำรวจขายปลีก','산지 매입가':'ราคารับซื้อจากสวน','도매 게시가':'ราคาประกาศขายส่ง','민간 도매 참고가':'ราคาอ้างอิงขายส่ง (เอกชน)','산지 주간 참고가':'ราคาอ้างอิงหน้าสวนรายสัปดาห์'}
MARKET_TH={'DIT 방콕 조사':'สำรวจราคา DIT กรุงเทพฯ','핑콩 수출 매입점':'จุดรับซื้อปิงโค้ง','프라오 수출 매입':'จุดรับซื้อพร้าว','란므앙 시장':'ตลาดล้านเมือง','주 단위 집계':'ข้อมูลรายสัปดาห์'}
VAR_TH={'남독마이 시통':'น้ำดอกไม้สีทอง','고품질 망고':'มะม่วงคุณภาพสูง','แก้วขมิ้นดิบ (생망고)':'แก้วขมิ้นดิบ','ส้มเขียวหวาน (감귤)':'ส้มเขียวหวาน'}
GRADE_TH={'미표기':'ไม่ระบุ','혼합':'คละ'}
ICONS={
'두리안': '<path d="M70 30L74 13Q78 8 83 13L80 32" fill="#72552e"/><path d="M34 45L35 32L49 34L59 24L70 30L84 25L96 34L110 33L114 45L127 51L123 64L133 75L123 85L127 99L112 105L105 117L91 115L78 123L66 117L52 121L44 109L29 106L30 93L18 82L26 71L20 58Z" fill="#82a447" stroke="#49622f" stroke-width="3"/><path d="M31 77Q46 49 75 50Q104 51 121 77Q108 105 75 111Q44 107 31 77Z" fill="#f9dc78" stroke="#597539" stroke-width="4"/><path d="M75 55Q60 77 75 107M47 74Q46 64 59 61M91 64Q103 66 107 77" fill="none" stroke="#fff1b3" stroke-width="5" stroke-linecap="round"/>',
'아보카도': '<path d="M75 11C92 11 97 36 106 53C117 74 126 87 117 105C103 132 47 132 33 105C24 87 33 74 44 53C53 36 58 11 75 11Z" fill="#91b653" stroke="#42633b" stroke-width="6"/><path d="M75 25C85 25 90 48 99 64C111 85 112 100 99 110C86 121 64 121 51 110C38 100 39 85 51 64C60 48 65 25 75 25Z" fill="#f1e39a"/><circle cx="75" cy="89" r="23" fill="#a76a46" stroke="#74482f" stroke-width="3"/>',
'망고': '<path d="M86 21Q96 5 116 13Q110 31 91 30" fill="#438c43"/><path d="M79 23Q112 11 123 44Q137 84 94 113Q59 130 28 100Q10 82 26 55Q42 28 79 23Z" fill="#ffc54d" stroke="#b77b24" stroke-width="3"/><path d="M28 66Q38 35 80 29Q100 25 112 36Q82 33 54 72Q39 97 36 104Q22 94 28 66" fill="#ff9b38"/><path d="M56 42Q42 50 38 66" fill="none" stroke="#fff0a0" stroke-width="6" stroke-linecap="round"/>',
'람야이(용안)': '<path d="M77 32L55 8M76 31L113 10M76 31L37 48M76 31L91 90" stroke="#705537" stroke-width="5" fill="none" stroke-linecap="round"/><path d="M66 20Q35 1 19 18Q40 40 66 20M84 19Q110 0 133 17Q110 39 84 19" fill="#4a9347"/>'+''.join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#c99553" stroke="#93612d" stroke-width="2"/><circle cx="{x-5}" cy="{y-7}" r="3" fill="#e8c185"/>' for x,y,r in [(43,48,22),(82,45,24),(112,67,22),(57,83,25),(91,100,22)])+'<circle cx="29" cy="100" r="24" fill="#bc8a49" stroke="#93612d" stroke-width="2"/><circle cx="29" cy="100" r="19" fill="#fff1cc"/><circle cx="29" cy="100" r="10" fill="#38271c"/><circle cx="26" cy="96" r="3" fill="#fff"/>',
'오렌지·감귤':'<path d="M77 31Q83 10 114 13Q110 36 77 31" fill="#3c934b"/><path d="M75 32L70 15" stroke="#75532b" stroke-width="5"/><circle cx="65" cy="73" r="49" fill="#f59423" stroke="#cf681b" stroke-width="3"/><path d="M34 53Q42 37 57 35" fill="none" stroke="#ffd17b" stroke-width="7" stroke-linecap="round"/><circle cx="107" cy="96" r="30" fill="#ffad36" stroke="#df781f" stroke-width="3"/><circle cx="107" cy="96" r="24" fill="#ffda85"/>'+''.join(f'<path d="M107 96L{x} {y}" stroke="#fff0bf" stroke-width="3"/>' for x,y in [(107,73),(127,85),(127,107),(107,119),(87,107),(87,85)]),
'파파야': (
    '<ellipse cx="75" cy="66" rx="40" ry="59" transform="rotate(24 75 66)" fill="#83a84a" stroke="#456e31" stroke-width="3"/>'
    '<ellipse cx="75" cy="66" rx="35" ry="54" transform="rotate(24 75 66)" fill="#ff9b42"/>'
    '<ellipse cx="75" cy="66" rx="16" ry="36" transform="rotate(24 75 66)" fill="#ffc879"/>'
    + ''.join(f'<circle cx="{x}" cy="{y}" r="4" fill="#443123"/>'
              for x,y in [(83,40),(87,49),(77,49),(80,58),(71,57),(74,66),(82,67),(71,76),(66,69),(62,80),(66,87),(57,92)])
)}

def fruit_svg(fruit):
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 150 132">'+ICONS[fruit]+'</svg>'

def data_uri(svg): return 'data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode()

def region_svg(i):
    color=['#248456','#a26a27','#376aab'][i]
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 150 90"><path d="M8 76L44 29L68 56L95 13L143 76Z" fill="#dbe9d9" stroke="#a0bca7" stroke-width="2"/><path d="M75 7a23 23 0 0 0-23 23c0 18 23 40 23 40s23-22 23-40A23 23 0 0 0 75 7Z" fill="{color}"/><circle cx="75" cy="30" r="15" fill="white"/><text x="75" y="37" text-anchor="middle" font-size="21" font-family="sans-serif" font-weight="bold" fill="{color}">{i+1}</text></svg>'

def compare_record(r,records):
    keys=('region','market','fruit','variety','grade','kind','source')
    before=[x for x in records if x['date']<r['date'] and all(x[k]==r[k] for k in keys)]
    if not before: return None
    prev=max(before,key=lambda x:x['date'])
    a=(r['low']+r['high'])/2; b=(prev['low']+prev['high'])/2
    return (100*(a-b)/b,prev['date']) if b else None

def thai_speech(r, records):
    age=(today_th()-date.fromisoformat(r['date'])).days
    d=date.fromisoformat(r['date'])
    months=['มกราคม','กุมภาพันธ์','มีนาคม','เมษายน','พฤษภาคม','มิถุนายน','กรกฎาคม','สิงหาคม','กันยายน','ตุลาคม','พฤศจิกายน','ธันวาคม']
    def num(n): return f'{n:g}'
    date_text=f'วันที่ {d.day} {months[d.month-1]} ปี {d.year+543}'
    when='ข้อมูลวันนี้' if age==0 else 'ข้อมูลเมื่อวาน' if age==1 else 'ราคาล่าสุดที่มีข้อมูล ไม่ใช่ราคาวันนี้'
    amount=num(r['low']) if r['low']==r['high'] else f'{num(r["low"])} ถึง {num(r["high"])}'
    var=VAR_TH.get(r['variety'],r['variety']); grade=GRADE_TH.get(r['grade'],r['grade'])
    result=f'{FRUITS[r["fruit"]]} {var} จังหวัดหรือพื้นที่ {REGION_TH[r["region"]]} {MARKET_TH.get(r["market"],"")} {KIND_TH.get(r["kind"],"")} เกรด {grade} {when} {date_text} ราคา {amount} บาทต่อกิโลกรัม'
    c=compare_record(r,records)
    if c:
        pct,old=c; p=date.fromisoformat(old)
        result+=f' เทียบกับข้อมูลวันที่ {p.day} {months[p.month-1]} ราคา '+('เพิ่มขึ้น' if pct>0 else 'ลดลง' if pct<0 else 'เท่าเดิม')+(f' {abs(pct):.1f} เปอร์เซ็นต์' if pct else '')
    return result

def speech_html(items, ko=False, *, guide=False, compact=False):
    # Native click inside iframe is required by iOS browser speech policies.
    payload=json.dumps(items,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    unavailable='태국어 음성을 기기에서 사용할 수 없어. 설정에서 태국어 음성을 추가해 줘.' if ko else 'ไม่พบเสียงภาษาไทยในเครื่อง กรุณาเปิดใช้เสียงภาษาไทยในการตั้งค่า'
    playing='태국어 음성 재생 중' if ko else 'กำลังอ่านภาษาไทย'
    button_style = ""
    if guide:
        button_style = (
            "button{min-height:36px;font-size:13px;padding:4px;white-space:nowrap}"
            " #status{font-size:10px;overflow-wrap:anywhere}"
        )
    if compact:
        button_style = "button{min-height:35px;font-size:16px;padding:0 4px} #status{overflow-wrap:anywhere}"
    return '''<!doctype html><html lang="th"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;font-family:system-ui,sans-serif;background:transparent}#buttons{display:flex;gap:6px;flex-wrap:wrap}button{flex:1;min-width:54px;min-height:50px;background:#f3f3f8;color:#2d2a4a;border:1px solid #dcdbe7;border-radius:12px;font-size:20px;font-weight:700;cursor:pointer}button:focus-visible{outline:3px solid #1550b0}#status{font-size:12px;color:#4f4b64;margin-top:4px;line-height:1.2}'''+button_style+'''</style><div id="buttons"></div><div id="status" role="status"></div><script>const items='''+payload+''';const unavailable='''+json.dumps(unavailable,ensure_ascii=False)+''';const playing='''+json.dumps(playing,ensure_ascii=False)+''';const synth=window.speechSynthesis;const status=document.getElementById('status');let active=null;if(synth){synth.getVoices();synth.addEventListener('voiceschanged',()=>synth.getVoices());}function speak(text){if(!synth||!window.SpeechSynthesisUtterance){status.textContent=unavailable;return;}const voices=synth.getVoices();const th=voices.find(v=>/^th([-_]|$)/i.test(v.lang));if(voices.length&&!th){status.textContent=unavailable;return;}synth.cancel();const u=new SpeechSynthesisUtterance(text);u.lang='th-TH';if(th)u.voice=th;u.rate=0.88;active=u;u.onstart=()=>{status.textContent=playing};u.onend=()=>{status.textContent='';active=null};u.onerror=()=>{status.textContent=unavailable;active=null};synth.speak(u);}for(const item of items){const b=document.createElement('button');b.type='button';b.textContent=item.label;b.setAttribute('aria-label',item.aria||item.text);b.onclick=()=>speak(item.text);document.getElementById('buttons').appendChild(b);}</script></html>'''

def main():
    import streamlit as st
    import streamlit.components.v1 as components
    import pandas as pd
    st.set_page_config(page_title='ราคาผลไม้ภาคเหนือ | Thai Fruit',page_icon='🥭',layout='centered')
    st.markdown('''<style>.block-container{max-width:720px;padding:1.3rem 1rem 2rem} [data-testid="stMetricValue"]{font-size:2.3rem!important} div[data-testid="stButton"] button{min-height:52px;border-radius:14px;font-weight:700} div[data-testid="stButton"] button p{font-size:1.03rem} .pricebig{font-size:clamp(38px,9vw,64px);font-weight:800;line-height:1.15;letter-spacing:-1px;color:inherit}.unit{font-size:18px;font-weight:500;letter-spacing:0}.subtle{font-size:14px;color:#4f4b64}.fruithead{display:flex;align-items:center;gap:10px}.fruithead img{width:80px;height:70px;object-fit:contain} @media(max-width:480px){.block-container{padding-left:.7rem;padding-right:.7rem}}</style>''',unsafe_allow_html=True)

    st.markdown('''<style>
    .price-date {
        font-size:clamp(28px,7vw,40px);
        font-weight:800;
        line-height:1.2;
        font-variant-numeric:tabular-nums;
    }
    .st-key-price_comparison .price-date {
        font-size:clamp(20px,5vw,36px);
    }
    .st-key-price_comparison .pricebig {
        font-size:clamp(25px,6.5vw,52px);
        overflow-wrap:anywhere;
    }
    .st-key-price_comparison .unit {
        white-space:nowrap;
    }
    .block-container {
        padding-bottom:calc(9rem + env(safe-area-inset-bottom, 0px));
    }
    .st-key-home_footer_space {
        height:4rem;
    }
    :root {
        --flag-navy:#2d2a4a;
        --flag-red:#a51931;
        --flag-white:#fff;
        --muted-ink:#4f4b64;
        --field-border:#827e95;
    }
    .stApp, .stApp [data-testid="stHeader"] {
        color-scheme:light;
        background:var(--flag-white);
        color:var(--flag-navy);
    }
    .stApp :is([data-testid="stMarkdownContainer"], [data-testid="stWidgetLabel"],
                [data-testid="stMetric"], [data-testid="stExpander"] summary,
                [data-testid="stToolbar"]) {
        color:var(--flag-navy);
    }
    .stApp :is([data-testid="stMarkdownContainer"], [data-testid="stWidgetLabel"],
                [data-testid="stExpander"] summary) :is(p, span, h1, h2, h3, h4) {
        color:inherit;
    }
    .stApp [data-testid="stCaptionContainer"],
    .stApp [data-testid="stMarkdownContainer"] .app-summary {
        color:var(--muted-ink);
    }
    .stApp [data-testid="stMarkdownContainer"] a {
        color:var(--flag-red);
        text-decoration:underline;
    }
    .stApp :is([data-baseweb="input"], [data-baseweb="base-input"],
                [data-baseweb="select"] > div) {
        background-color:var(--flag-white);
        color:var(--flag-navy);
    }
    .stApp :is([data-baseweb="input"], [data-baseweb="select"] > div) {
        border-color:var(--field-border);
    }
    .stApp :is([data-baseweb="input"], [data-baseweb="select"]) input {
        color:var(--flag-navy);
        caret-color:var(--flag-navy);
    }
    .stApp input::placeholder {
        color:var(--muted-ink);
        opacity:1;
    }
    .stApp :is([data-baseweb="input"], [data-baseweb="select"]) svg {
        color:var(--flag-navy);
        fill:currentColor;
    }
    .stApp [data-baseweb="tag"] {
        background:#f8e9ed;
        color:var(--flag-navy);
    }
    .stApp [data-baseweb="tag"] span {
        color:inherit;
    }
    [data-baseweb="popover"] :is([role="listbox"], [role="option"],
                                  [data-baseweb="calendar"], [data-baseweb="calendar"] button) {
        color:var(--flag-navy);
        background-color:var(--flag-white);
    }
    [data-baseweb="popover"] :is([role="option"]:hover, [role="option"][aria-selected="true"],
                                  [data-baseweb="calendar"] button:hover) {
        background-color:#f3e5ea;
    }
    .stApp [data-testid="stAlertContainer"] {
        background-color:#f4f2f8;
        color:var(--flag-navy);
    }
    .stApp :is([data-testid="stButton"], [data-testid="stFormSubmitButton"],
               [role="radiogroup"] label, [data-testid="stExpander"] summary)
            [data-testid="stMarkdownContainer"] {
        color:inherit;
    }
    .stApp :is(button, input, [role="combobox"], summary):focus-visible {
        outline:2px solid var(--flag-red);
        outline-offset:2px;
    }
    .stApp :is([data-testid="stButton"], [data-testid="stFormSubmitButton"]) button:disabled {
        color:var(--muted-ink);
        background:#f3f2f6;
        opacity:1;
    }
    :is(.st-key-language, .st-key-search_view) [role="radiogroup"] label {
        box-sizing:border-box;
        min-height:38px;
        padding:5px 12px;
        border:1px solid #c8c6d6;
        border-radius:8px;
        background:#fff;
        color:var(--flag-navy);
    }
    :is(.st-key-language, .st-key-search_view) [role="radiogroup"] label p {
        color:inherit !important;
        font-weight:700;
    }
    :is(.st-key-language, .st-key-search_view) [role="radiogroup"] label:has(input:checked) {
        background:var(--flag-navy);
        color:#fff;
        border-color:var(--flag-navy);
    }
    :is(.st-key-language, .st-key-search_view) [role="radiogroup"] label:has(input:focus-visible) {
        outline:2px solid var(--flag-red);
        outline-offset:2px;
    }
    .flag-stripe {
        height:5px;
        border-radius:4px;
        background:linear-gradient(90deg,#a51931 0 16.67%,#efeff5 16.67% 33.33%,#2d2a4a 33.33% 66.67%,#efeff5 66.67% 83.33%,#a51931 83.33%);
    }
    .app-title {
        text-align:center;
        color:var(--flag-navy);
        padding:0;
        font-size:clamp(24px,5vw,34px);
    }
    .app-summary {
        text-align:center;
        color:#5c5a6b;
        font-size:clamp(10px,2.8vw,13px);
        white-space:nowrap;
        font-variant-numeric:tabular-nums;
    }
    .st-key-home_heading [data-testid="stHorizontalBlock"],
    .st-key-fruit_grid [data-testid="stHorizontalBlock"] {
        flex-wrap:nowrap !important;
        gap:.6rem;
    }
    .st-key-home_heading [data-testid="stHorizontalBlock"] > div,
    .st-key-fruit_grid [data-testid="stHorizontalBlock"] > div {
        min-width:0 !important;
    }
    .st-key-home_heading [data-testid="stHorizontalBlock"] > div:first-child {
        flex:1 1 0 !important;
    }
    .st-key-home_heading [data-testid="stHorizontalBlock"] > div:last-child {
        flex:0 0 122px !important;
    }
    .fruit-choice-title {
        font-size:1.05rem;
        line-height:36px;
        color:var(--flag-navy);
        padding:0;
    }
    .st-key-fruit_grid [data-testid="stHorizontalBlock"] > div {
        flex:1 1 0 !important;
    }
    .stApp div[data-testid="stButton"] button,
    .stApp div[data-testid="stFormSubmitButton"] button {
        color:var(--flag-navy);
        border-color:#deddea;
        background-color:white;
    }
    .stApp .st-key-fruit_grid div[data-testid="stButton"] button {
        background-color:#faf5f6;
        border-color:#eadde0;
    }
    .stApp .st-key-home_search div[data-testid="stButton"] button,
    .stApp .st-key-home_search button {
        background-color:var(--flag-red);
        color:white;
        border-color:var(--flag-red);
    }
    .st-key-region_choices div[data-testid="stHorizontalBlock"] {
        flex-wrap:nowrap !important;
        gap:.35rem;
    }
    .st-key-region_choices div[data-testid="stHorizontalBlock"] > div {
        min-width:0 !important;
        flex:1 1 0 !important;
    }
    .st-key-region_choices :is(.st-key-region0, .st-key-region1, .st-key-region2) {
        gap:.25rem;
    }
    .st-key-page_actions {
        position:fixed !important;
        z-index:990;
        bottom:calc(2.75rem + env(safe-area-inset-bottom, 0px));
        left:50%;
        transform:translateX(-50%);
        box-sizing:border-box;
        width:min(100%, 720px) !important;
        padding:.55rem 1rem;
        background:var(--flag-white);
        box-shadow:0 -3px 14px rgba(0,0,0,.14);
        border-radius:16px;
    }
    .st-key-page_actions button {
        min-height:64px !important;
        padding:.25rem;
    }
    .st-key-page_actions button p {
        font-size:2rem !important;
        line-height:1.2;
    }
    .st-key-page_actions .st-key-home_search button {
        min-height:44px !important;
    }
    .st-key-page_actions .st-key-home_search button p {
        font-size:1rem !important;
    }
    @media (max-width:480px) {
        .st-key-price_comparison div[data-testid="stHorizontalBlock"],
        .st-key-page_actions div[data-testid="stHorizontalBlock"] {
            flex-wrap:nowrap !important;
            gap:.4rem;
        }
        .st-key-price_comparison div[data-testid="stHorizontalBlock"] > div,
        .st-key-page_actions div[data-testid="stHorizontalBlock"] > div {
            min-width:0 !important;
            flex:1 !important;
        }
    }
    </style>''', unsafe_allow_html=True)
    for i,fruit in enumerate(FRUITS):
        st.markdown(f'''<style>.st-key-fruit{i} button{{background-image:url('{data_uri(fruit_svg(fruit))}');background-repeat:no-repeat;background-position:center 9px;background-size:auto 72px;min-height:114px!important;align-items:flex-end!important;padding-bottom:10px!important;}} .st-key-fruit{i} button p{{font-size:1.13rem!important;}}</style>''',unsafe_allow_html=True)
    for i in range(3):
        st.markdown(f'''<style>.st-key-region{i} button{{background-image:url('{data_uri(region_svg(i))}');background-repeat:no-repeat;background-position:center 5px;background-size:auto 25px;min-height:71.5px!important;padding:30px 2px 4px!important;justify-content:center!important}} .st-key-region{i} button p{{font-size:.8rem!important;white-space:nowrap;}}</style>''',unsafe_allow_html=True)
    st.markdown('<div class="flag-stripe" aria-hidden="true"></div>', unsafe_allow_html=True)
    language=st.radio('Language / ภาษา / 언어',['ไทย','한국어'],horizontal=True,label_visibility='collapsed',key='language')
    ko=language=='한국어'
    def t(k,h):return h if ko else k
    names_th = FRUITS | {name: thai for name, (_, thai) in EXTRA_FRUITS.items()}
    names_th.update({name: thai for thai, name in VEGETABLES.items()})
    def fl(f):return {'오렌지·감귤':'감귤'}.get(f,f) if ko else names_th.get(f, f)
    def rl(r):return r if ko else REGION_TH[r]
    def kl(k):return k if ko else KIND_TH.get(k,k)
    def audio(items,height=84,*,compact=False):components.html(speech_html(items,ko,compact=compact),height=height,scrolling=False)
    if 'page_v2' not in st.session_state:st.session_state.page_v2='home'
    if st.session_state.get('fruit_v2') not in FRUITS:
        st.session_state.update(fruit_v2=None,region_v2=None)
    if 'region_v2' not in st.session_state:st.session_state.region_v2=None
    def home_reset():st.session_state.update(page_v2='home',fruit_v2=None,region_v2=None)
    def search_page():
        st.session_state.update(page_v2='search', search_view='feed')
    @st.cache_data(ttl=REFRESH_INTERVAL,show_spinner=False)
    def collect():
        tasks, source_status = province_tasks(FARM_PROVINCES)
        tasks += [(f'{market} · {fruit}', fetch_fruit, (fruit, slug, market_slug))
                  for market_slug, (_, market, _) in CHECK_MARKETS.items()
                  for fruit, (slug, _) in MAJOR_FRUITS.items() if slug]
        tasks += [(f'MOC/DIT · {fruit}', fetch_moc, (fruit, keyword))
                  for fruit, (_, keyword) in MAJOR_FRUITS.items()]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(collect_source, tasks))
        return [r for data, _ in results for r in data], source_status + [status for _, status in results], datetime.now(ZoneInfo('Asia/Bangkok')).isoformat()
    is_home = st.session_state.page_v2 == 'home'
    if is_home:
        live, status, checked_at = collect()
    else:
        live, status, checked_at = [], [], None
    previous=st.session_state.get('last_records_v3',[])
    try:
        records = store(live, seeds=SEED)
    except (OSError,sqlite3.Error):
        baseline = merge_records(SEED, previous)
        records = merge_records(baseline, accepted_updates(live, baseline))
        st.warning(t('บันทึกประวัติไม่ได้ เก็บข้อมูลเดิมไว้ในหน้านี้','서버 기록 저장 불가 · 현재 접속의 이전 가격 유지'))
    st.session_state.last_records_v3=records
    st.session_state.last_render_v3=time.monotonic()
    # Run the scheduled source check while a client is connected.
    @st.fragment(run_every=REFRESH_INTERVAL)
    def heartbeat():
        if time.monotonic()-st.session_state.last_render_v3>=REFRESH_INTERVAL.total_seconds():
            st.rerun(scope='app')
    if is_home:
        heartbeat()
    title = t('ราคาผลไม้ภาคเหนือ', '태국 북부 과일 시세')
    summary = t('บาท/กก.', '바트/kg')
    if checked_at:
        local_time = datetime.fromisoformat(checked_at).strftime('%m-%d %H:%M')
        summary += f' · {t("ตรวจสอบ", "최근 조회")} {local_time} {t("(ไทย)", "(태국)")}'
    st.markdown(f'<h1 class="app-title">{html.escape(title)}</h1>'
                f'<div class="app-summary">{html.escape(summary)}</div>', unsafe_allow_html=True)
    def go_back():
        if st.session_state.page_v2 == 'search':
            st.session_state.page_v2 = 'home'
        elif st.session_state.region_v2 is not None:
            st.session_state.region_v2 = None
        else:
            home_reset()

    def page_actions():
        at_home = st.session_state.page_v2 == 'home' and st.session_state.fruit_v2 is None
        if at_home:
            st.markdown('<div class="st-key-home_footer_space" aria-hidden="true"></div>', unsafe_allow_html=True)
        with st.container(key='page_actions'):
            if at_home:
                st.button(t('ค้นหาราคา','시세 검색'), key='home_search',
                          on_click=search_page, use_container_width=True)
            refresh, back, home = st.columns(3)
            refresh.button('↻', help=t('อัปเดตราคา', '새로고침'), key='page_refresh',
                           on_click=collect.clear, disabled=not is_home, use_container_width=True)
            back.button('←', help=t('ย้อนกลับ', '뒤로가기'), key='page_back',
                        on_click=go_back, disabled=at_home, use_container_width=True)
            home.button('🏠', help=t('หน้าหลัก', '홈'), key='page_home',
                        on_click=home_reset, use_container_width=True)

    if st.session_state.page_v2=='home':
        fruit=st.session_state.fruit_v2;region=st.session_state.region_v2
        if fruit is None:
            with st.container(key='home_heading'):
                heading, listen = st.columns((3, 1))
                with heading:
                    label = t('เลือกผลไม้', '과일 선택')
                    st.markdown(f'<h2 class="fruit-choice-title">{html.escape(label)}</h2>',
                                unsafe_allow_html=True)
                with listen:
                    guide = t('ฟังวิธีใช้', '사용법 듣기')
                    instructions = [{
                        'label': '🔊 ' + guide,
                        'aria': guide,
                        'text': 'เลือกภาพผลไม้ที่ต้องการ แล้วเลือกพื้นที่ จากนั้นกดปุ่มลำโพงเพื่อฟังราคา',
                    }]
                    components.html(speech_html(instructions, ko, guide=True), height=72,
                                    scrolling=False)
            with st.container(key='fruit_grid'):
                fruits = list(FRUITS)
                for start in range(0, len(fruits), 2):
                    columns = st.columns(2)
                    for i, (column, name) in enumerate(zip(columns, fruits[start:start + 2]), start):
                        with column, st.container(key=f'fruit{i}'):
                            st.button(fl(name), key=f'pickfruit{i}', use_container_width=True,
                                      on_click=st.session_state.update,
                                      kwargs={'fruit_v2': name, 'region_v2': None})
        elif region is None:
            st.markdown(f'<div class="fruithead"><img alt="" src="{data_uri(fruit_svg(fruit))}"><h2>{html.escape(fl(fruit))}</h2></div>',unsafe_allow_html=True)
            st.subheader(t('2 · เลือกพื้นที่','2 · 지역 선택'))
            with st.container(key='region_choices'):
                columns = st.columns(len(REGIONS))
                for i, (column, region_name) in enumerate(zip(columns, REGIONS)):
                    with column, st.container(key=f'region{i}'):
                        available = home_latest(records, region_name, fruit)
                        date_label = available[0]['date'] if available else t('ไม่มีข้อมูล', '날짜 없음')
                        st.markdown(f'**{date_label}**')
                        st.button(f'{i+1} · {rl(region_name)}', key=f'pickregion{i}',
                                  use_container_width=True, on_click=st.session_state.update,
                                  kwargs={'region_v2': region_name})
                        audio([{
                            'label': f'🔊 {i+1}',
                            'aria': t('ฟังชื่อพื้นที่', '지역명 듣기') + ' · ' + rl(region_name),
                            'text': REGION_TH[region_name],
                        }], height=78, compact=True)
        else:
            st.markdown(f'<div class="fruithead"><img alt="" src="{data_uri(fruit_svg(fruit))}"><div><h2>{html.escape(fl(fruit))}</h2><b>📍 {html.escape(rl(region))}</b></div></div>',unsafe_allow_html=True)
            rows=home_latest(records,region,fruit)
            def show_prices(category, label, source_rows=rows):
                st.subheader(label)
                category_rows = [r for r in source_rows if category in r['kind']]
                if not category_rows:
                    st.info(t('ยังไม่มีข้อมูลราคา', '가격 미확보'))
                for r in category_rows:
                    with st.container(border=True):
                        weekly = r['source'] == 'NABC/OAE' and '주간' in r['kind']
                        st.caption(t('วันสิ้นสุดสัปดาห์ราคา', '시세 기준 주차 종료일') if weekly
                                   else t('วันที่อ้างอิงราคา', '가격 기준일'))
                        st.markdown(f'<div class="price-date">{html.escape(r["date"])}</div>', unsafe_allow_html=True)
                        age=(today_th()-date.fromisoformat(r['date'])).days
                        if weekly: st.caption(t('ราคาเฉลี่ยรายสัปดาห์ระดับจังหวัด', '주 단위 주간 산지가'))
                        elif age==0: st.success('🟢 '+t('วันนี้','당일'))
                        elif age==1:st.warning('🟠 '+t('เมื่อวาน','전일'))
                        else:st.warning('🕒 '+t('ราคาล่าสุดที่มีข้อมูล ไม่ใช่ราคาวันนี้','과거 자료 · 오늘 가격 아님'))
                        st.caption((r['market'] if ko else MARKET_TH.get(r['market'],r['market']))+' · '+kl(r['kind'])+' · '+r['source'])
                        if r in SEED and r not in live:st.caption(t('ข้อมูลอ้างอิงเดิม','기존 참고자료'))
                        st.markdown(f'<div class="pricebig">{html.escape(price(r))} <span class="unit">฿/kg</span></div>',unsafe_allow_html=True)
                        c=compare_record(r,records)
                        if c:
                            pct,prev=c; arrow='↑' if pct>0 else '↓' if pct<0 else '→'; color='green' if pct>0 else 'red' if pct<0 else 'gray'
                            st.markdown(f':{color}[**{arrow} {abs(pct):.1f}%**] · '+t('เทียบข้อมูล','비교 기준')+' '+prev)
                            st.caption(t('คำนวณจากค่ากลางของช่วงราคา','가격 범위의 중간값 기준'))
                        else:st.caption('— '+t('ไม่มีข้อมูลเปรียบเทียบ','비교 자료 없음'))
                        audio([{'label':'🔊 '+t('ฟังราคา','가격 듣기'),'text':thai_speech(r,records)}])
                        with st.expander(t('รายละเอียดและแหล่งข้อมูล','품종·등급·출처')):
                            st.write((r['variety'] if ko else VAR_TH.get(r['variety'],r['variety']))+' · '+t('เกรด','등급')+' '+(r['grade'] if ko else GRADE_TH.get(r['grade'],r['grade'])))
                            st.markdown(f'[{t("แหล่งข้อมูล","출처")}: {r["source"]}]({r["url"]})')
                            if r in SEED and r not in live:st.caption(t('ข้อมูลอ้างอิงเดิม ยังไม่ได้ตรวจสอบซ้ำในครั้งนี้','V1에서 가져온 참고자료 · 이번에 원문 재검증하지 않음'))

            with st.container(border=True, key='price_comparison'):
                farmgate, wholesale = st.columns(2, gap='small')
                with farmgate:
                    show_prices('산지', t('ราคาหน้าสวน', '산지가격'))
                with wholesale:
                    show_prices('도매', t('ราคาขายส่ง', '도매가격'))
            show_prices('소매', t('ราคาขายปลีก', '소매가격'))
            retail_reference = home_latest(records, BANGKOK, fruit) + home_latest(records, ONLINE, fruit)
            if retail_reference:
                show_prices('소매', t('ราคาอ้างอิงขายปลีก · กรุงเทพฯ / ออนไลน์',
                                    '소매 참고가 · 방콕 / 온라인'), retail_reference)
            wholesale_reference = home_latest(records, CENTRAL, fruit)
            if wholesale_reference:
                show_prices('도매', t('ราคาอ้างอิงขายส่ง · ตลาดภาคกลาง',
                                    '도매 참고가 · 중부 시장'), wholesale_reference)

            if not rows:
                st.info(t('ยังไม่เคยได้รับข้อมูลราคาของพื้นที่นี้','이 지역은 아직 확보된 가격 기록이 없어'))
                audio([{'label':'🔊 '+t('ฟัง','듣기'),'text':f'{FRUITS[fruit]} {REGION_TH[region]} ยังไม่มีข้อมูลราคาที่ยืนยันได้'}])
                alternatives=latest([r for r in records if r['region'] in REGIONS and r['region']!=region and r['fruit']==fruit and date.fromisoformat(r['date'])<=today_th()])
                if alternatives:
                    st.subheader(t('ราคาอ้างอิงจากพื้นที่อื่น (ไม่ใช่ราคาพื้นที่นี้)','다른 지역 참고가격 (선택 지역 가격 아님)'))
                    for alt_region in REGIONS:
                        alt=next((r for r in alternatives if r['region']==alt_region),None)
                        if alt:
                            with st.container(border=True):
                                st.write(f'**📍 {rl(alt_region)} · {price(alt)} ฿/kg**')
                                st.caption(alt['date']+' · '+kl(alt['kind'])+' · '+alt['source'])
                                if alt in SEED and alt not in live:st.caption(t('ข้อมูลอ้างอิงเดิม','기존 참고자료'))
                                audio([{'label':'🔊 '+t('ฟังราคา','가격 듣기'),'text':thai_speech(alt,records)}])
                                st.markdown(f'[{t("แหล่งข้อมูล","출처")}]({alt["url"]})')
    else:
        search_fruits = MAJOR_FRUITS | EXTRA_FRUITS

        province_sources = {'nabc_cm': '치앙마이', 'nabc_cr': '치앙라이'}
        government_sources = {**{key: ('NABC/OAE', region) for key, region in province_sources.items()},
                              'dit': ('MOC/DIT', BANGKOK)}

        @st.cache_data(ttl=REFRESH_INTERVAL, show_spinner=False)
        def lookup(market_ids, selections, include_all_vegetables):
            selected_regions = [province_sources[key] for key in market_ids if key in province_sources]
            tasks, source_status = province_tasks(selected_regions) if selected_regions and any(
                name in MAJOR_FRUITS for name in selections
            ) else ([], [])
            for market_id in market_ids:
                selected_major = [name for name in selections if name in MAJOR_FRUITS]
                if market_id in province_sources:
                    continue
                if market_id == 'dit':
                    for name in selected_major:
                        tasks.append(('MOC/DIT', fetch_moc, (name, MAJOR_FRUITS[name][1])))
                    continue
                _, market_name, _ = CHECK_MARKETS[market_id]
                for fruit_name in selections:
                    if fruit_name in search_fruits:
                        slug, _ = search_fruits[fruit_name]
                        if slug:
                            tasks.append((market_name, fetch_fruit, (fruit_name, slug, market_id)))
                if include_all_vegetables or any(name not in search_fruits for name in selections):
                    tasks.append((market_name, fetch_vegetables, market_id))
            with ThreadPoolExecutor(max_workers=8) as pool:
                return [([], status) for status in source_status] + list(pool.map(collect_source, tasks))

        def refresh_search(market_ids, selections, *, include_all_vegetables=False):
            with st.spinner(t('กำลังดึงราคา', '시세 불러오는 중')):
                fetched = lookup(tuple(sorted(market_ids)), tuple(sorted(selections)), include_all_vegetables)
                updates = [record for batch, _ in fetched for record in batch
                           if include_all_vegetables or record['fruit'] in selections]
                try:
                    updated = store(updates, seeds=SEED)
                except (OSError, sqlite3.Error):
                    updated = merge_records(records, accepted_updates(updates, records))
                    st.warning(t('บันทึกประวัติไม่ได้', '시세 기록을 저장하지 못했어'))
                st.session_state.last_records_v3 = updated
            if not updates:
                st.info(t('ไม่พบราคาใหม่ แสดงข้อมูลเดิมที่มี', '새 시세를 가져오지 못했어. 저장된 자료를 표시해.'))
            return updated

        def market_label(market):
            if market in government_sources:
                name, region = government_sources[market]
            else:
                region, name, _ = CHECK_MARKETS[market]
            return f'{rl(region)} · {name if ko else MARKET_TH.get(name, name)}'

        views = {'feed': t('ราคาล่าสุดตามตลาด', '시장별 최신'),
                 'lookup': t('ค้นหาสินค้า', '품목 검색')}
        view = st.radio(t('มุมมองราคา', '시세 화면'), list(views), horizontal=True,
                        format_func=views.get, key='search_view', label_visibility='collapsed')
        if view == 'feed':
            for market_id, (_, name, kind) in CHECK_MARKETS.items():
                with st.container(border=True):
                    st.subheader(market_label(market_id))
                    st.caption(kl(kind))
                    if st.button(t('อัปเดตตลาดนี้', '이 시장 조회'), key=f'fetch_{market_id}'):
                        records = refresh_search((market_id,), tuple(search_fruits), include_all_vegetables=True)
                    history = [r for r in records if r['market'] == name and source_date(r['date'])]
                    entries = [(r, compare_record(r, history)) for r in latest(history)]
                    entries.sort(key=lambda entry: (entry[0]['date'], bool(entry[1] and entry[1][0])), reverse=True)
                    if not entries:
                        st.info(t('ยังไม่มีราคาที่บันทึกไว้', '저장된 시세 없음'))
                        continue
                    st.caption(t('วันที่ราคาล่าสุด', '최신 가격 기준일') + ' · ' + entries[0][0]['date'])

                    def show_entry(entry):
                        r, change = entry
                        trend = f' · {"▲" if change[0] > 0 else "▼"} {abs(change[0]):.1f}%' if change and change[0] else ''
                        st.markdown(f'**{fl(r["fruit"])} · {price(r)} ฿/kg**{trend}')
                        st.caption(f'{r["date"]} · {r["variety"]}')
                        st.markdown(f'[{t("แหล่งข้อมูล", "원자료")}]({r["url"]})')
                    for entry in entries[:5]:
                        show_entry(entry)
                    if len(entries) > 5:
                        with st.expander(t('ดูราคาเพิ่มเติม', '이 시장 시세 더 보기')):
                            for entry in entries[5:]:
                                show_entry(entry)
            st.caption(t('เชียงใหม่ · ยังไม่มีแหล่งราคาขายส่งที่อัปเดตสม่ำเสมอ',
                         '치앙마이 · 정기 갱신 도매 시세 미확인'))
        else:
            options = list(dict.fromkeys([*search_fruits, *VEGETABLES.values(),
                                          *(r['fruit'] for r in records)]))
            with st.form('market_lookup'):
                market_ids = st.multiselect(t('ตลาด', '시장'), [*CHECK_MARKETS, *government_sources],
                                            default=['taladlanmuang'], format_func=market_label)
                selections = st.multiselect(t('สินค้า', '품목'), options, format_func=fl)
                kinds = st.multiselect(t('ประเภทราคา', '가격 종류'), sorted({r['kind'] for r in records}), format_func=kl)
                start = st.date_input(t('วันที่เริ่มต้น','시작일'), today_th()-timedelta(days=30), max_value=today_th())
                end = st.date_input(t('วันที่สิ้นสุด','종료일'), today_th(), max_value=today_th())
                keyword = st.text_input(t('พันธุ์ / เกรด', '품종·등급 검색'))
                submitted = st.form_submit_button(t('ค้นหาราคา', '조회'))
            if submitted and (not market_ids or not selections or start > end):
                st.warning(t('เลือกตลาด สินค้า และช่วงวันที่ให้ถูกต้อง', '시장과 품목을 선택하고 날짜 범위를 확인해 줘.'))
            elif submitted:
                records = refresh_search(market_ids, selections)
                st.session_state.market_search_filters_v2 = (market_ids, selections, kinds, start, end, keyword)
            if 'market_search_filters_v2' in st.session_state:
                market_ids, selections, kinds, start, end, keyword = st.session_state.market_search_filters_v2
                names = {CHECK_MARKETS[key][1] for key in market_ids if key in CHECK_MARKETS}
                official = {government_sources[key] for key in market_ids if key in government_sources}
                candidates = [r for r in records if r['market'] in names
                              or (r['source'], r['region']) in official]
                rows = filtered(candidates, [*REGIONS, CENTRAL, ONLINE, BANGKOK],
                                selections, kinds, start, end)
                if keyword.strip():rows=[r for r in rows if keyword.strip().casefold() in ' '.join(str(r[k]) for k in ('market','variety','grade','source')) .casefold() or keyword.strip().casefold() in ' '.join([MARKET_TH.get(r['market'],''),VAR_TH.get(r['variety'],''),GRADE_TH.get(r['grade'],'')]).casefold()]
                st.write(t('ผลการค้นหา','검색 결과')+f' {len(rows)}')
                if not rows:st.info(t('ไม่พบข้อมูล','해당 조건에 확인된 자료 없음'))
                for r in rows:
                    with st.container(border=True):
                        st.write(f'**{fl(r["fruit"])} · {price(r)} ฿/kg**')
                        st.caption(f'{r["date"]} | {rl(r["region"])} | {r["market"] if ko else MARKET_TH.get(r["market"],r["market"])} | {kl(r["kind"])} | {r["variety"] if ko else VAR_TH.get(r["variety"],r["variety"])} | {t("เกรด","등급")} {r["grade"] if ko else GRADE_TH.get(r["grade"],r["grade"])}')
                        st.markdown(f'[{t("แหล่งข้อมูล","원자료")} · {r["source"]}]({r["url"]})')
                series={}
                for r in rows:series.setdefault(tuple(r[k] for k in ('region','market','fruit','variety','grade','kind','source')),[]).append(r)
                eligible={k:v for k,v in series.items() if len({r['date'] for r in v})>=2}
                if eligible:
                    key=st.selectbox(t('แนวโน้มราคาเงื่อนไขเดียวกัน','동일 조건 가격 추이'),list(eligible),format_func=lambda k:' / '.join(k if ko else (rl(k[0]),MARKET_TH.get(k[1],k[1]),fl(k[2]),VAR_TH.get(k[3],k[3]),GRADE_TH.get(k[4],k[4]),kl(k[5]),k[6])))
                    df=pd.DataFrame(eligible[key]).sort_values('date').set_index('date')[['low','high']].rename(columns={'low':t('ต่ำสุด','최저·게시가'),'high':t('สูงสุด','최고·게시가')});st.line_chart(df)
                else:st.caption(t('จะแสดงกราฟเมื่อมีข้อมูลอย่างน้อย 2 วันในเงื่อนไขเดียวกัน','동일 조건 날짜 2건 이상일 때 그래프 표시'))
    page_actions()
    with st.expander(t('สถานะข้อมูลและเว็บไซต์ต้นทาง','수집 상태 및 원본 조회')):
        st.caption(t('ตรวจสอบทุก 30 นาทีขณะเปิดหน้าหลัก · ราคาหน้าสวน NABC · ราคาขายส่ง CheckRaka · ราคาขายปลีก MOC/DIT กรุงเทพฯ และ Makro PRO',
                     '홈 화면을 열어 둔 동안 30분마다 조회 · NABC 산지 · CheckRaka 도매 · MOC/DIT 방콕 소매 · Makro PRO 온라인 회원가'))
        for label, result in status:
            if isinstance(result, int):
                st.write(f'{label} · {result} ' + t('รายการ', '건'))
            else:
                st.write(f'{label} · ' + t('ดึงข้อมูลไม่ได้', '조회 불가'))
        st.markdown(f'- [ตลาดล้านเมือง]({MARKET})\n- [Farm Plus · แผนที่ราคารายจังหวัด]({FARM_PLUS}/map)\n- [ราคาหน้าสวน](https://farmgateprice.nabc.go.th/prices)\n- [API](https://agriapi.nabc.go.th/home/price)')
        st.caption(t('ประวัติอาจหายเมื่อเซิร์ฟเวอร์รีเซ็ต เสียงภาษาไทยขึ้นอยู่กับอุปกรณ์และเบราว์เซอร์','서버 초기화 시 기록이 사라질 수 있음. 태국어 음성은 기기·브라우저 지원에 의존.'))

if __name__=='__main__': main()
