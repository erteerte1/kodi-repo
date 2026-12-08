# -*- coding: utf-8 -*-
"""Pure helpers for local and opt-in Kodi directory integrations."""
import json, os, re, unicodedata
from urllib.parse import urlsplit, parse_qsl, unquote, quote

KINDS=('movies','shows','search')
# Kinds learned as a template with {query}: a search word or a year.
TEMPLATE_KINDS=('search','search_shows','year')
# Genre name -> names used by the local library and by addons (HU/EN/DE).
GENRES={
 'Akció':['Akció','Action','Aktion','Akció & Kaland','Action & Adventure'],
 'Animációs':['Animációs','Animáció','Animation','Rajzfilm','Zeichentrick','Anime'],
 'Családi':['Családi','Family','Familie'],
 'Dokumentum':['Dokumentum','Documentary','Dokumentation','Doku'],
 'Dráma':['Dráma','Drama'],
 'Életrajzi':['Életrajzi','Biography','Biografie'],
 'Fantasy':['Fantasy','Fantasztikus'],
 'Háborús':['Háborús','War','Krieg'],
 'Horror':['Horror'],
 'Kaland':['Kaland','Adventure','Abenteuer','Akció & Kaland','Action & Adventure'],
 'Krimi':['Krimi','Crime','Bűnügyi'],
 'Misztikus':['Misztikus','Mystery','Rejtély'],
 'Romantikus':['Romantikus','Romance','Romantik'],
 'Sci-fi':['Sci-fi','Science Fiction','Scifi','Sci-Fi & Fantasy'],
 'Sport':['Sport'],
 'Thriller':['Thriller'],
 'Történelmi':['Történelmi','History','Historical','Historie','Geschichte'],
 'Vígjáték':['Vígjáték','Comedy','Komödie','Komédia'],
 'Western':['Western'],
 'Zenés':['Zenés','Musical','Music','Musik','Zene'],
}

def genre_kind(k):
    return isinstance(k,str) and k.startswith('genre:') and k[6:] in GENRES

def valid_kind(k): return k in KINDS or k in ('year','search_shows') or genre_kind(k)
MARK='{query}'
SENSITIVE=re.compile(r'password|passwd|pwd|secret|token|authorization|cookie|session|sessionid|apikey|signature|credentials?|auth|bearer',re.I)
SENSITIVE_JOINED=re.compile(r'(api|access|auth|refresh|id|session|csrf|xsrf)(key|token|id|secret)',re.I)
VOLATILE=re.compile(r'_|t|ts|time|timestamp|rnd|rand|random|nocache|cache|cb|cachebuster',re.I)

def sensitive_key(k):
    """Whole-word check: 'auth' or 'api_key' is blocked, 'author' is not."""
    k=unquote(str(k))
    tokens=[t for t in re.split(r'[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])',k) if t]
    joined=''.join(tokens)
    return any(SENSITIVE.fullmatch(t) for t in tokens) or bool(SENSITIVE_JOINED.fullmatch(joined))

def normalized(s):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD',str(s).casefold()) if not unicodedata.combining(c)).split())

def safe_route(aid,path,search=False):
    if not isinstance(path,str) or not re.fullmatch(r'[A-Za-z0-9._-]+',aid or '') or len(path)>3000: return False
    try:
        u=urlsplit(path)
        return (u.scheme=='plugin' and u.netloc==aid and not u.fragment and not re.search(r'[\x00-\x1f]',unquote(path))
                and (path.count(MARK)==1 if search else MARK not in path)
                and not any(sensitive_key(k) for k,v in parse_qsl(u.query))
                and not any(SENSITIVE.fullmatch(unquote(p)) for p in u.path.split('/')))
    except (ValueError,TypeError): return False

def read_json(profile,name,default):
    try:
        with open(os.path.join(profile,name),encoding='utf-8') as f: data=json.load(f)
        return data if isinstance(data,type(default)) else default
    except (OSError,ValueError): return default

def write_json(profile,name,data):
    os.makedirs(profile,exist_ok=True)
    path=os.path.join(profile,name)
    with open(path+'.tmp','w',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(path+'.tmp',path)

def routes(profile):
    raw=read_json(profile,'catalog_routes_v4.json',{})
    return {aid:{k:[p for p in vs if safe_route(aid,p,k in TEMPLATE_KINDS)] for k,vs in entry.items() if valid_kind(k) and isinstance(vs,list)} for aid,entry in raw.items() if isinstance(entry,dict)}

def render(p,term): return p.replace(MARK,quote(term,safe=''))

YEAR_IN_TITLE=re.compile(r'[\(\[]\s*((?:19|20)\d\d)\s*[\)\]]|[-–|/]\s*((?:19|20)\d\d)\s*$')
NOISE=re.compile(r'\b(magyar(ul)?|szinkron(os|nal)?|feliratos|felirattal|hun|hu|eng|online|teljes film|film|hd|fullhd|full hd|uhd|4k|1080p|720p|480p|bluray|web-?dl|webrip|dvdrip|cam|ts)\b',re.I)

import time as _time
def _plausible(y): return 1890<=y<=_time.localtime().tm_year+1

def _bare_year(t):
    """'Tenger 2012 HD' -> 2012; not for titles that are only a number ('1917')."""
    t=normalized(NOISE.sub(' ',strip_tags(t)))
    m=re.search(r'^(.*\S)\s+((?:19|20)\d\d)$',t)
    return (m.group(1),int(m.group(2))) if m and _plausible(int(m.group(2))) else (t,0)

def title_year(t):
    m=YEAR_IN_TITLE.search(strip_tags(t))
    if m and _plausible(int(m.group(1) or m.group(2))): return int(m.group(1) or m.group(2))
    return _bare_year(re.sub(r'\[[^\]]*\]|\([^\)]*\)','',strip_tags(t)))[1]

def clean_title(t):
    """'[B]Avatar (2009) [HD] - Magyar szinkron[/B]' -> 'avatar'"""
    t=strip_tags(t)
    t=re.sub(r'\[[^\]]*\]|\([^\)]*\)','',t)          # [HD], (2009), (Szinkronos)
    t=re.sub(r'\s[-–|/]\s*((?:19|20)\d\d)\s*$','',t)   # "Cím - 2009"
    t=_bare_year(t)[0]
    t=re.sub(r'[^0-9a-z ]+',' ',t)
    t=re.sub(r'^(the|a|az|der|die|das|le|la|les)\s+','',' '.join(t.split()))
    return t.strip()

def row_year(r):
    y=r.get('year',0)
    if isinstance(y,int) and y>0: return y
    m=r.get('tmdb') or {}
    if isinstance(m.get('year'),int) and m['year']>0: return m['year']
    return title_year(r.get('title',''))

def tmdb_key(r):
    m=r.get('tmdb') or {}
    return ('tmdb',m['type'],m['id']) if m.get('id') and m.get('type') else None

def group_key(row):
    kind=row.get('kind','')
    if kind=='episode':
        if row.get('showtitle') and row.get('season',-1)>=0 and row.get('episode',-1)>=0:
            return ('episode',clean_title(row['showtitle']),row['season'],row['episode'])
        return ('route',row['source'],row['path'])
    tk=tmdb_key(row)
    if tk: return tk
    title=clean_title(row.get('title',''))
    if not title: return ('route',row['source'],row['path'])
    return ('title',title,row_year(row))

def relevance(g,term):
    """3 same title, 2 title starts with the term, 1.5 all words in the title,
    1.2 / 1 / 0.5 the term starts a word or appears inside one (Hungarian suffixes),
    0 not in the title at all (the addon matched on plot, actor etc.)."""
    q=clean_title(term) or normalized(term)
    if not q: return 0
    words=[w for w in q.split() if len(w)>1] or q.split()
    best=0
    for r in g:
        m=r.get('tmdb') or {}
        for t in (r.get('title',''),r.get('showtitle',''),m.get('title',''),m.get('original','')):
            c=clean_title(t)
            if not c: continue
            padded=' %s '%c
            if c==q: s=3
            elif c.startswith(q+' '): s=2
            elif all(' %s '%w in padded for w in words): s=1.5
            elif c.startswith(q): s=1.2
            elif any(' %s'%w in padded for w in words): s=1
            elif q in c: s=0.5
            else: s=0
            best=max(best,s)
    return best

def _rep_score(r):
    y=r.get('year',0)
    return (r.get('source')=='local', bool(r.get('tmdb')), isinstance(y,int) and y>0, row_year(r)>0, bool(r.get('thumb')), bool(r.get('plot')))

def group(rows):
    """Same cleaned title (+ same year when known) -> one entry; related titles adjacent."""
    groups={}; order=[]; seen=set()
    for r in rows:
        route=(r['source'],r['path'])
        if route in seen: continue
        seen.add(route)
        k=group_key(r)
        if k not in groups: groups[k]=[]; order.append(k)
        groups[k].append(r)
    # Items without a year join the title's only known year; with two different
    # known years (remakes) they stay apart and are listed next to them.
    years={}
    for k in order:
        if k[0]=='title' and k[2]: years.setdefault(k[1],set()).add(k[2])
    for k in list(order):
        if k[0]=='title' and not k[2] and len(years.get(k[1],()))==1:
            target=('title',k[1],next(iter(years[k[1]])))
            groups[target].extend(groups.pop(k)); order.remove(k)
    # Rows TMDb did not identify join the one TMDb title they clearly belong to.
    by_title={}
    for k in order:
        if k[0]=='tmdb':
            for r in groups[k]:
                m=r.get('tmdb') or {}
                for t in {clean_title(r.get('title','')),clean_title(m.get('title','')),clean_title(m.get('original',''))}:
                    if t: by_title.setdefault(t,set()).add(k)
    for k in list(order):
        if k[0]!='title': continue
        cands=[c for c in by_title.get(k[1],()) if not k[2] or abs((row_year(groups[c][0]) or k[2])-k[2])<=1]
        if len(cands)==1:
            groups[cands[0]].extend(groups.pop(k)); order.remove(k)
    def sort_title(k):
        if k[0]=='route': return k
        if k[0]=='tmdb': return clean_title((groups[k][0].get('tmdb') or {}).get('title') or groups[k][0].get('title',''))
        return k[1]
    first={}
    for i,k in enumerate(order):
        first.setdefault(sort_title(k),i)
    order.sort(key=lambda k:(first[sort_title(k)],-(k[2] if k[0]=='title' else row_year(groups[k][0]) if k[0]=='tmdb' else 0)))
    out=[]
    for k in order:
        g=groups[k]; g.sort(key=_rep_score,reverse=True); out.append(g)
    return out

KODI_TAG=re.compile(r'\[/?[A-Za-z]+[^\]]*\]')
def strip_tags(s): return KODI_TAG.sub('',str(s)).strip()

def remote_row(aid,name,v,kind):
    if not isinstance(v,dict): return None
    path=v.get('file',''); typ=v.get('type',''); folder=v.get('filetype')=='directory'
    title=v.get('title') or v.get('label') or ''
    if not isinstance(title,str) or not title.strip() or title.strip() in ('.','..'): return None
    if not safe_route(aid,path): return None
    # Do not treat navigation entries as playable films. Untyped folders stay folders.
    if typ not in ('movie','tvshow','episode','season','musicvideo'): typ='directory' if folder else 'video'
    if kind=='movies' and typ in ('episode','tvshow','season'): return None
    if kind=='shows' and typ=='movie': return None
    plain=strip_tags(title)
    if re.match(r'^\W*(következő|előző|next|previous|keresés|search|lapozás|page\s+\d+)',plain,re.I) or NEXT_PAGE.match(plain): return None
    def num(key,default):
        v0=v.get(key,default); return v0 if isinstance(v0,int) else default
    return {'source':aid,'source_name':name,'path':path,'folder':folder,'kind':typ,'title':title,'year':num('year',0),'plot':str(v.get('plot') or ''),'thumb':str(v.get('thumbnail') or ''),'showtitle':str(v.get('showtitle') or ''),'season':num('season',-1),'episode':num('episode',-1),'genre':[str(g) for g in v.get('genre') or [] if g] if isinstance(v.get('genre'),list) else ([str(v['genre'])] if v.get('genre') else [])}

NEXT_PAGE=re.compile(r'^\W*(következő|tovább|további|next|more|weiter|suivant|successiv|>>|»|›)',re.I)

def next_page(aid,files,current,seen):
    """Return the addon's own 'next page' folder, if it offers one."""
    for v in files or []:
        if not isinstance(v,dict) or v.get('filetype')!='directory': continue
        label=str(v.get('label') or v.get('title') or '')
        # Kodi colour/bold tags are common around paging labels.
        label=strip_tags(label)
        path=v.get('file','')
        if NEXT_PAGE.match(label) and path!=current and path not in seen and safe_route(aid,path):
            return path
    return None

# Local-only search history: store terms, not provider URLs or results.
HISTORY_FILE='search_history.json'
HISTORY_LIMIT=30

def history_key(term):
    return ' '.join(unicodedata.normalize('NFC',term).casefold().split())

def history_terms(profile):
    out=[]; seen=set()
    for term in read_json(profile,HISTORY_FILE,[]):
        if not isinstance(term,str) or not term.strip(): continue
        key=history_key(term)
        if key in seen: continue
        seen.add(key); out.append(term.strip())
        if len(out)>=HISTORY_LIMIT: break
    return out

def remember_term(profile,term):
    term=term.strip()
    if not term: return
    terms=[t for t in history_terms(profile) if history_key(t)!=history_key(term)]
    write_json(profile,HISTORY_FILE,([term]+terms)[:HISTORY_LIMIT])

def remove_term(profile,term):
    write_json(profile,HISTORY_FILE,[t for t in history_terms(profile) if history_key(t)!=history_key(term)])


def directory_jobs(config,kind,term=None):
    """Use a trained search when available; otherwise search only trained lists."""
    keys=('movies','shows') if kind=='both' else (kind,)
    if kind=='search': keys=('search','search_shows')      # an add-on may have a separate series search
    partial=kind=='search' and not (config.get('search') or config.get('search_shows'))
    if partial: keys=('movies','shows')
    return [(k,render(path,term) if k in ('search','search_shows') else path,partial) for k in keys for path in config.get(k,[])]


def genre_matches(row,genre):
    names=[normalized(n) for n in GENRES.get(genre,[])]
    have=[normalized(g) for g in list(row.get('genre') or [])+list((row.get('tmdb') or {}).get('genres') or [])]
    return any(n and n in g for g in have for n in names)

def matches_title(row,term):
    needle=normalized(term or '')
    return bool(needle and any(needle in normalized(row.get(k) or '') for k in ('title','showtitle')))


# Dubbed / subtitled, recognised from the title the source gives.
DUB = re.compile(r'\b(szinkron\w*|magyar hang\w*|hun ?dub|hu ?dub|magyarul|eredeti magyar)\b', re.I)
SUB = re.compile(r'\b(felirat\w*|hun ?sub|hu ?sub|magyar felirat\w*|subbed|hunsub)\b', re.I)

def audio_tag(row):
    """From the source's title, then from the start of its own description."""
    for text in (row.get('title', '') + ' ' + row.get('label', ''), str(row.get('plot') or '')[:300]):
        t = strip_tags(text); n = normalized(t)
        if SUB.search(t) or SUB.search(n): return 'felirat'
        if DUB.search(t) or DUB.search(n): return 'szinkron'
    return ''

def source_order(rows, pref='Szinkron elöl'):
    """Local library first, then by dubbing preference; otherwise the original order."""
    rank = {'Szinkron elöl': {'szinkron': 0, '': 1, 'felirat': 2},
            'Felirat elöl': {'felirat': 0, '': 1, 'szinkron': 2}}.get(pref, {})
    return sorted(rows, key=lambda r: (r.get('source') != 'local', rank.get(audio_tag(r), 1)))

# Season / episode numbers written in a title: S01E02, 1x02, "1. évad 2. rész", "Season 1 Episode 2".
EP_PATTERNS = [re.compile(p, re.I) for p in (
    r'\bs(\d{1,2})\s*[\.\-_ ]?\s*e(\d{1,3})\b',
    r'\b(\d{1,2})x(\d{1,3})\b',
    r'\b(\d{1,2})\.?\s*(?:évad|evad|szezon|season|staffel|saison|stagione)\W{0,3}(\d{1,3})\.?\s*(?:rész|resz|epizód|epizod|episode|folge|épisode|episodio)',
    r'\b(?:season|évad|evad|staffel)\s*(\d{1,2})\W{1,3}(?:episode|rész|resz|epizód|folge)\s*(\d{1,3})\b',
)]
EP_ONLY = re.compile(r'(?:^|\b)(?:(\d{1,3})\.\s*(?:rész|resz|epizód|epizod)|(?:episode|rész|resz|epizód|epizod|folge|e)\s*(\d{1,3}))\b', re.I)
SEASON_ONLY = re.compile(r'(?:^|\b)(?:(\d{1,2})\.\s*(?:évad|evad|szezon)|(?:season|évad|evad|staffel|saison|s)\s*0?(\d{1,2}))\b', re.I)

def episode_numbers(text):
    t = strip_tags(text or '')
    for p in EP_PATTERNS:
        m = p.search(t)
        if m: return int(m.group(1)), int(m.group(2))
    return None

def row_episode(row):
    if row.get('season', -1) >= 0 and row.get('episode', -1) >= 0:
        return row['season'], row['episode']
    return episode_numbers(row.get('title', '')) or episode_numbers(row.get('label', ''))


# ---- per-source switches and language ------------------------------------------

SOURCE_FILE = 'source_flags.json'
LANG_GUESS = [(r'zdf|ard|3sat|arte|mdr|ndr|wdr|swr|br24|kika|daserste|mediathek|orf|srf', 'de'),
              (r'rai|mediaset|la7|infinity|italia', 'it'), (r'france|tf1|m6|canal|arte\.fr|franceinfo', 'fr'),
              (r'bbc|itv|channel ?4|uktv|my5', 'en'), (r'ceska|ivysilani|ct24|nova\.cz|voyo\.cz', 'cs'),
              (r'tvp|vod\.pl|polsat', 'pl'), (r'rtvs|joj|markiza', 'sk')]

def source_flags(profile):
    f = read_json(profile, SOURCE_FILE, {})
    return f if isinstance(f, dict) else {}

def guess_lang(aid, name=''):
    t = (aid + ' ' + (name or '')).lower()
    for pat, code in LANG_GUESS:
        if re.search(pat, t): return code
    return 'hu'

def source_lang(profile, aid, name='', flags=None):
    f = (flags if flags is not None else source_flags(profile)).get(aid, {})
    return f.get('lang') or guess_lang(aid, name)

def source_on(profile, aid, what, flags=None):
    return (flags if flags is not None else source_flags(profile)).get(aid, {}).get(what, True)

def set_source_flag(profile, aid, key, value):
    f = source_flags(profile); f.setdefault(aid, {})[key] = value; write_json(profile, SOURCE_FILE, f)
