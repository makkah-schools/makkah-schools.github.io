"""Builds data.js (and the encrypted secure.js) from the Makkah schools spreadsheet.
Usage: SCHOOL_ADMIN_PASSWORD='...' python3 tools/prepare.py <schools.xlsx> [tools/sectors-makkah.json] [data.js]
data.js holds school data only. Principals' national ID, mobile and e-mail (and the assigned person/phone)
go only into secure.js, encrypted with AES-256-GCM; the key is derived from the admin password
(PBKDF2-SHA256, 600,000 iterations). Without SCHOOL_ADMIN_PASSWORD, secure.js is not written."""
import sys, re, json, collections, base64, secrets, openpyxl

import os
here = os.path.dirname(os.path.abspath(__file__))
xlsx = sys.argv[1]
sectors_json = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, 'sectors-makkah.json')
out = sys.argv[3] if len(sys.argv) > 3 else os.path.join(here, '..', 'data.js')

def n(x):
    x = str(x or '')
    x = re.sub('[ً-ٰٟـ]', '', x)
    x = re.sub('[أإآٱ]', 'ا', x).replace('ة', 'ه').replace('ى', 'ي')
    x = re.sub(r'[^ء-ي0-9 ]', ' ', x)
    return re.sub(r'\s+', ' ', x).strip()

def clean(x):
    x = str(x or '').replace('ـ', '')
    x = re.sub(r'[A-Za-z]', '', x)
    x = re.sub(r'[_.]+', ' ', x)
    x = re.sub(r'\s*[-–—]+\s*', ' - ', x)
    x = re.sub(r'\s*/\s*', ' / ', x)
    x = re.sub(r'\s+', ' ', x).strip(' -/،,')
    x = re.sub(r'^مدينة\s+', '', x)
    x = re.sub(r'مك[ةه]\s*ال\s*مكرم[ةه]|مك[ةه]المكرم[ةه]|مك[ةه] المكرم[ةه]', 'مكة المكرمة', x)
    x = re.sub(r'^مك[ةه](?=$| )(?! المكرمة)', 'مكة المكرمة', x)
    x = x.replace('االليث', 'الليث').replace('الفنفذة', 'القنفذة')
    x = re.sub(r'^اظم$', 'أضم', x)
    return x

# ---------- read spreadsheet ----------
# cells holding a link (an Excel hyperlink or =HYPERLINK("url","text"), e.g. «رابط موقع المدرسة») keep the URL;
# every other cell keeps its value as shown in Excel
ws_f = openpyxl.load_workbook(xlsx).worksheets[0]
ws_v = openpyxl.load_workbook(xlsx, data_only=True).worksheets[0]
def link_of(c):
    if c.hyperlink is not None and c.hyperlink.target: return c.hyperlink.target.strip()
    if isinstance(c.value, str) and c.value.lstrip().upper().startswith('=HYPERLINK('):
        m = re.search(r'"(https?://[^"]+)"', c.value)
        if m: return m.group(1).strip()
    return None
rows = []
for rf, rv in zip(ws_f.iter_rows(), ws_v.iter_rows()):
    rows.append(tuple(link_of(cf) or cv.value for cf, cv in zip(rf, rv)))
hdr_i = next(i for i, r in enumerate(rows) if r and 'الرقم الوزاري' in [str(c or '').strip() for c in r])
hdr = [str(c or '').strip() for c in rows[hdr_i]]
col = {h: i for i, h in enumerate(hdr) if h}
title = next((str(c) for r in rows[:hdr_i] for c in r if c), '')
recs = [r for r in rows[hdr_i + 1:] if r and r[col['الرقم الوزاري']]]

# every column of the sheet, in its original order; personal columns go only to the encrypted file
SENSITIVE = {'هوية مدير المدرسة', 'البريد الإلكتروني لمدير المدرسة', 'جوال مدير المدرسة'}
# «المكلفة» and «الهاتف» are not shown any more: the site keeps deputy details (اسم/رقم/هوية الوكيل/ة) in Firebase,
# readable only by the database owner. Values found here are handed over once as pendingDeputy.
LEGACY = {'المكلفة', 'الهاتف'}
ORDER = [h for h in hdr if h and h not in LEGACY]
PUBLIC_COLS = [h for h in ORDER if h not in SENSITIVE]
SECRET_COLS = [h for h in ORDER if h in SENSITIVE]
def cell(v):
    if v is None: return ''
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return str(v).strip()

STAGE = {'ابتدائ': 'المرحلة الابتدائية', 'متوسط': 'المرحلة المتوسطة', 'ثانوي': 'المرحلة الثانوية'}
def stage(v):
    for k, s in STAGE.items():
        if k in n(v).replace('ي', 'ي'): return s
    return clean(v)
def etype(v):
    t = n(v)
    if 'تحفيظ' in t: return 'تحفيظ القرآن الكريم'
    if 'تربيه خاص' in t: return 'تربية خاصة'
    if 'الكبار' in t: return 'تعليم الكبار'
    if 'جامع' in t: return 'معاهد الجامعة الإسلامية'
    if 'تعليم عام' in t: return 'تعليم عام'
    return clean(v)
def office(v):
    t = n(v)
    if 'اعاق' in t: return 'ذوي الإعاقة'
    if 'موهوب' in t: return 'الموهوبين'
    return stage(v)

# ---------- Makkah city sectors (from the Makkah schools guide; ministry numbers already corrected) ----------
guide = json.load(open(sectors_json, encoding='utf-8'))
def sector_of(s):
    t = n(s)
    for k, v in [('الشمال', 'قطاع الشمال'), ('الجنوب', 'قطاع الجنوب'), ('الشرق', 'قطاع الشرق'), ('الغرب', 'قطاع الغرب'), ('بحره', 'بحرة'), ('الجموم', 'الجموم')]:
        if k in t: return v
    return ''
by_rev = {str(x['code']).strip(): sector_of(x['sector']) for x in guide}
by_name = collections.defaultdict(set)
for x in guide: by_name[(n(x['name']), x['gender'])].add(sector_of(x['sector']))

KW = [('مكة المكرمة', r'مك[ه]'), ('الجموم', r'جموم'), ('بحرة', r'بحره'), ('الليث', r'الليث'),
      ('القنفذة', r'قنفذ|المظيلف|(^| )حلي($| )|دوقه|(^| )القوز($| )'), ('أضم', r'اضم|اظم'), ('العرضيات', r'العرضي')]
def kw(t):
    for gv, p in KW:
        if re.search(p, t): return gv
    return ''

# ---------- «أخصائي/ات الإدارة المدرسية» ----------
# The names come from a sheet made from a PDF, so one person can be written several ways
# («موس ى», «املطرفي», «بدربن», «ناصرأحمد», «عبد الله»/«عبدالله», hidden direction marks).
# Each name is tidied, spellings of the same person are grouped, and the most frequent spelling is kept.
SPEC = next((h for h in ORDER if re.search('[أا]خصائي', h)), None)
BIDI = re.compile('[\u200e\u200f\u202a-\u202e\u2066-\u2069]')
def split_al(t):
    # «العزيزالحاتمي» -> «العزيز الحاتمي»; «عبدالله» and «عبدالرحمن» stay as they are
    for m in re.finditer('ال', t):
        pre, suf = t[:m.start()], t[m.start() + 2:]
        if len(pre) >= 3 and len(suf) >= 4 and not re.search('(عبد|[اأ]بو)$', pre):
            return pre + ' ' + split_al('ال' + suf)
    return t
def person(v):
    x = re.sub(r'\s+', ' ', BIDI.sub('', str(v or ''))).strip()
    x = re.sub(r'^د\s*\.\s*', 'د. ', x)
    x = re.sub(r'(\S) ([يى])(?= |$)', r'\1\2', x)          # «موس ى» -> «موسى»
    x = re.sub(r'(?<![^ ])امل(?=\S{2})', 'الم', x)         # «املطرفي» -> «المطرفي»
    x = re.sub(r'(?<=[^\sال])أحمد', ' أحمد', x)            # «ناصرأحمد» -> «ناصر أحمد»
    x = re.sub(r'(?<=\S{2})بن(?= )', ' بن', x)             # «بدربن علي» -> «بدر بن علي»
    return re.sub(r'\s+', ' ', ' '.join(split_al(t) for t in x.split(' '))).strip()
def pkey(x):
    return ''.join(w for w in n(x).split() if w not in ('بن', 'د')).replace('يحيي', 'يحي')
def near1(a, b):
    # one letter changed, added or dropped
    if abs(len(a) - len(b)) > 1: return False
    if len(a) == len(b): return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b): a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))
spec_name = {}
if SPEC:
    forms = collections.Counter(person(r[col[SPEC]]) for r in recs if person(r[col[SPEC]]))
    groups_ = {}
    for f, c in forms.items(): groups_.setdefault(pkey(f), collections.Counter())[f] += c
    keys = sorted(groups_, key=lambda k: -sum(groups_[k].values()))
    for i, k in enumerate(keys):  # a rare spelling one letter away from a frequent one joins it
        for big in keys[:i]:
            if len(k) >= 10 and k in groups_ and big in groups_ and near1(k, big):
                groups_[big].update(groups_.pop(k)); break
    for g in groups_.values():
        best = max(g.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        for f in g: spec_name[f] = best
    merged = {f: b for f, b in spec_name.items() if f != b}
    print('specialists', len(set(spec_name.values())), 'spellings merged', len(merged))
    for f, b in sorted(merged.items(), key=lambda kv: kv[1]): print('  ', f, '->', b)

schools, gov, sector, via, secrets_by_id = [], {}, {}, collections.Counter(), {}
for i, r in enumerate(recs):
    code = str(r[col['الرقم الوزاري']]).strip()
    name = re.sub(r'\s+', ' ', str(r[col['اسم المدرسة']] or '')).strip()
    gender = str(r[col['جنس المدرسة']] or '').strip()
    s = {'id': i, 'code': code, 'name': name,
         'stage': stage(r[col['المرحلة']]), 'gender': gender,
         'type': etype(r[col['نوع التعليم']]), 'office': office(r[col['مكتب التعليم']]),
         'town': clean(r[col['المدينة/القرية']]), 'authority': clean(r[col['السلطة']]),
         'region': clean(r[col['المنطقة الإدارية']]),
         'manager': re.sub(r'\s+', ' ', str(r[col['اسم مدير المدرسة']] or '')).strip(),
         '_mid': str(r[col['هوية مدير المدرسة']] or '').strip()}
    def opt(h):
        return str(r[col[h]] or '').strip() if h in col else ''
    secret = {'identity': s['_mid'], 'phone': opt('جوال مدير المدرسة'), 'email': opt('البريد الإلكتروني لمدير المدرسة')}
    secrets_by_id[i] = {k: v for k, v in secret.items() if v}
    dep = {k: v for k, v in (('name', opt('المكلفة')), ('phone', opt('الهاتف'))) if v}
    if dep: secrets_by_id[i]['pendingDeputy'] = dep
    secrets_by_id[i]['rawSecret'] = [cell(r[col[h]]) for h in SECRET_COLS]
    s['raw'] = [cell(r[col[h]]) for h in PUBLIC_COLS]
    if SPEC:
        s['specialist'] = spec_name.get(person(r[col[SPEC]]), '')
        s['raw'][PUBLIC_COLS.index(SPEC)] = s['specialist']
    sec = by_rev.get(code, '')
    if sec: via['guide-number'] += 1
    else:
        cands = by_name.get((n(name), gender), set()) - {''}
        if len(cands) == 1: sec = cands.pop(); via['guide-name'] += 1
    if sec in ('قطاع الشمال', 'قطاع الجنوب', 'قطاع الشرق', 'قطاع الغرب'):
        sector[i] = sec; gov[i] = 'مكة المكرمة'
    elif sec in ('الجموم', 'بحرة'):
        gov[i] = sec
    else:
        gv = kw(n(s['town'])) or kw(n(name))
        if gv: gov[i] = gv; via['keyword'] += 1
    schools.append(s)

# propagate governorate through identical towns and shared principals
for _ in range(4):
    bt, bm = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    for i, gv in gov.items():
        if n(schools[i]['town']): bt[n(schools[i]['town'])][gv] += 1
        if schools[i]['_mid']: bm[schools[i]['_mid']][gv] += 1
    added = 0
    for s in schools:
        i = s['id']
        if i in gov: continue
        for c in (bt.get(n(s['town'])), bm.get(s['_mid'])):
            if c and len(c) == 1:
                gov[i] = next(iter(c)); added += 1; via['propagated'] += 1; break
    if not added: break

# principals with several schools -> opaque group number (no ID leaves this script)
groups = collections.defaultdict(list)
for s in schools:
    if s['_mid']: groups[s['_mid']].append(s['id'])
gid, gno = {}, 0
for mid, ids in sorted(groups.items(), key=lambda kv: kv[1][0]):
    if len(ids) > 1:
        gno += 1
        for i in ids: gid[i] = gno

out_rows = []
for s in schools:
    i = s.pop('id'); s.pop('_mid')
    row = {'id': i, **s, 'gov': gov.get(i, 'غير محدد'), 'sector': sector.get(i, '')}
    if i in gid: row['group'] = gid[i]
    out_rows.append(row)

m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', xlsx)
HM = ['محرم', 'صفر', 'ربيع الأول', 'ربيع الآخر', 'جمادى الأولى', 'جمادى الآخرة', 'رجب', 'شعبان', 'رمضان', 'شوال', 'ذو القعدة', 'ذو الحجة']
date = f'{int(m.group(3))} {HM[int(m.group(2)) - 1]} {m.group(1)}هـ' if m else ''
build = secrets.token_hex(6)
meta = {'title': title, 'date': date, 'count': len(out_rows), 'build': build,
        'order': ORDER, 'cols': PUBLIC_COLS, 'secretCols': SECRET_COLS}
with open(out, 'w', encoding='utf-8') as f:
    f.write('window.SCHOOL_META=' + json.dumps(meta, ensure_ascii=False) + ';\n')
    f.write('window.SCHOOLS=' + json.dumps(out_rows, ensure_ascii=False, separators=(',', ':')) + ';\n')

import os as _os
pw = _os.environ.get('SCHOOL_ADMIN_PASSWORD', '')
secure_path = _os.path.join(_os.path.dirname(_os.path.abspath(out)), 'secure.js')
if pw:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    ITER = 600000
    salt, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    # keep the salt of the published secure.js: the key stays the same, so viewers stay signed in and the key
    # linked to the owner's account keeps working. The password must open the current file.
    if os.path.exists(secure_path) and os.environ.get('SCHOOL_NEW_SALT') != '1':
        prev = json.loads(open(secure_path, encoding='utf-8').read().split('=', 1)[1].rstrip().rstrip(';'))
        salt, ITER = base64.b64decode(prev['salt']), int(prev['iter'])
        key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(pw.encode('utf-8'))
        try: AESGCM(key).decrypt(base64.b64decode(prev['iv']), base64.b64decode(prev['ct']), None)
        except Exception: sys.exit('SCHOOL_ADMIN_PASSWORD does not open the current secure.js (set SCHOOL_NEW_SALT=1 to start a new key)')
    else:
        key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(pw.encode('utf-8'))
    plain = json.dumps({'build': build, 'rows': secrets_by_id}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ct = AESGCM(key).encrypt(iv, plain, None)
    b64 = lambda b: base64.b64encode(b).decode()
    with open(secure_path, 'w', encoding='utf-8') as f:
        f.write('window.SCHOOL_SECURE=' + json.dumps({'v': 1, 'build': build, 'iter': ITER, 'salt': b64(salt), 'iv': b64(iv), 'ct': b64(ct)}) + ';\n')
    print('secure.js written (encrypted)', len(ct), 'bytes')
else:
    print('SCHOOL_ADMIN_PASSWORD not set: secure.js not written')
print('schools', len(out_rows), 'groups', gno, dict(via))
print('gov', collections.Counter(r['gov'] for r in out_rows).most_common())
print('sector', collections.Counter(r['sector'] for r in out_rows).most_common())
print('type', collections.Counter(r['type'] for r in out_rows).most_common())
print('office', collections.Counter(r['office'] for r in out_rows).most_common())
print('stage', collections.Counter(r['stage'] for r in out_rows).most_common())
print('towns', len({r['town'] for r in out_rows}), collections.Counter(r['town'] for r in out_rows).most_common(12))
print(meta)
