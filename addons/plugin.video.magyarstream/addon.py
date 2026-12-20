# -*- coding: utf-8 -*-
"""Magyar Stream Gyűjtő – user interface. Collection logic lives in core.py."""
import json,sys,time,re,hashlib,os,zipfile
from urllib.parse import parse_qs
import xbmc,xbmcaddon,xbmcgui,xbmcplugin,xbmcvfs
from catalog import *
from core import (ID,TITLE,PROFILE,WIN,LABELS,label,rpc,plugin_rows,sources,name,local_rows,
                  cached_collect,drop_results,setting_bool,tmdb_settings,Progress)
import core, watch, tmdb, discovery, playback
from listitem import set_info
BASE=sys.argv[0]; HANDLE=int(sys.argv[1])
D=xbmcgui.Dialog()
PENDING='magyarstream.v4.pending'; CANDIDATE='magyarstream.v4.candidate'; RUNNING='magyarstream.v4.running'
CACHE='magyarstream.v5.groups'; NOWPLAYING='magyarstream.v5.nowplaying'
STATUS='magyarstream.v4.teaching_status'; LAST='magyarstream.v4.lastpath'
STATUS_MESSAGES={'outside':'Nem észleltük a kiválasztott addon találati mappáját.', 'absent':'A keresőszó nem látható a megfigyelt mappacímben. Az addon belső állapotban is tárolhatja a keresést.', 'embedded':'A keresőszó összetett paraméterben látszik, de nem sikerült egyértelműen rögzíteni.', 'multiple':'A keresőszó több helyen szerepel, ezért nem egyértelmű a keresési útvonal.', 'restricted':'A mappacím nem felel meg a biztonsági ellenőrzésnek.', 'exact':'A keresőszó felismerhető volt, de az útvonal nem menthető.', 'invalid':'A mappacím nem értelmezhető.'}
WIDGET=False   # set from ?widget=1: no dialogs, no progress windows

def url(action,**kw): return core.plugin_url(action,**kw)
def notice(s):
    if WIDGET: xbmc.log(ID+': '+s,xbmc.LOGINFO)
    else: D.ok(TITLE,s)
def finish(ok=True,content=None):
    if HANDLE<0: return            # started with RunPlugin (e.g. from the settings dialog)
    if content: xbmcplugin.setContent(HANDLE,content)
    xbmcplugin.endOfDirectory(HANDLE,succeeded=ok,cacheToDisc=False)

# ---- list items -------------------------------------------------------------

def item(label,path,folder=True,row=None,context=None,play=False,watched=False):
    li=xbmcgui.ListItem(label=label)
    if row: set_info(li,row,watched)
    if play: li.setProperty('IsPlayable','true')
    if context: li.addContextMenuItems(context)
    xbmcplugin.addDirectoryItem(HANDLE,path,li,isFolder=folder)
def entry(label,action,**kw): item(label,url(action,**kw))
def action_item(label,action,**kw): item(label,url(action,**kw),False)

def manual_sources():
    auto={r['addonid'] for r in plugin_rows()}
    extra=sorted([r for r in plugin_rows(False) if r['addonid'] not in auto],key=lambda r:normalized(name(r)))
    if not extra: notice('Nincs további engedélyezett plugin. A hiányzó addont a Kodi saját Kiegészítők menüjében ellenőrizd.'); finish(False); return
    current=read_json(PROFILE,'manual_sources.json',[])
    chosen=D.multiselect('Kézzel hozzáadott szolgáltatások',[name(r)+' – '+r['addonid'] for r in extra],preselect=[i for i,r in enumerate(extra) if r['addonid'] in current])
    if chosen is not None:
        if D.yesno(TITLE,'Mented a kijelölt kiegészítőket? Csak jogszerűen hozzáférhető videós szolgáltatást válassz. A meglévő betanítások nem törlődnek.'):
            write_json(PROFILE,'manual_sources.json',[extra[i]['addonid'] for i in chosen if 0<=i<len(extra)])
            D.notification(TITLE,'Forráslista frissítve')
            xbmc.executebuiltin('Container.Refresh')
    finish(False)

def source_list(rows):
    for r in rows: item(name(r),'plugin://'+r['addonid']+'/')
    if not rows: notice('Nincs megfelelő engedélyezett videókiegészítő.')
    finish()

def root():
    new=len(watch.new_episodes(PROFILE))
    if not any(routes(PROFILE).values()):
        action_item('[B]Első beállítás: szolgáltatások automatikus felismerése[/B]','discover_all')
    action_item('Közös film- és sorozatkeresés','search_ask')
    entry('Legutóbbi keresések','history')
    entry('Filmek – legutóbb hozzáadottak','catalog',kind='movies')
    entry('Sorozatok – legfrissebb epizódok','catalog',kind='shows')
    entry('Újdonságok – filmek és sorozatok','catalog',kind='both')
    entry('Figyelt sorozatok'+(' – [B]%d új epizód[/B]'%new if new else ''),'watchlist')
    entry('Folytatás – félbehagyott filmek és epizódok','resume')
    if tmdb_settings()[0]:
        entry('Neked ajánlott (a megnézettjeid alapján)','recommended')
        if account(): entry('Megnézendő lista (TMDb-fiók)','tmdb_watchlist')
        action_item('Keresés színészre vagy alkotóra','people_search')
        entry('Felfedezés (TMDb) – filmek','tmdb_menu',m='movie')
        entry('Felfedezés (TMDb) – sorozatok','tmdb_menu',m='tv')
    entry('Filmek műfaj szerint','genres',kind='movies')
    entry('Sorozatok műfaj szerint','genres',kind='shows')
    entry('Filmek év szerint','years',kind='movies')
    entry('Sorozatok év szerint','years',kind='shows')
    entry('Kedvenc filmcímek','favorites')
    entry('Filmio','filmio')
    entry('Szolgáltatások – beállítás és betanítás','setup')
    entry('Összes telepített videókiegészítő','all')
    action_item('Beállítások (TMDb, listák, háttérfrissítés, mentés)','settings')
    action_item('Forrásdiagnosztika','diagnostics')
    action_item('Hibajelentés készítése (fájlba, elküldéshez)','bug_report')
    if not tmdb_settings()[1]:
        action_item('[COLOR grey]Tipp: TMDb-kulcs megadásával leírás, szereplők és poszter jelenik meg[/COLOR]','settings')
    finish(content='files')

def setup():
    if WIN.getProperty(PENDING):
        try: pending=json.loads(WIN.getProperty(PENDING))
        except ValueError: pending={}
        step_label={1:'Keresés – első minta elfogadása, tovább a másodikra',2:'Keresés – két minta ellenőrzése és mentése'}.get(pending.get('stage'),'Betanítás befejezése – a megfigyelt menüpont mentése')
        action_item(step_label,'confirm')
        action_item('Betanítás megszakítása','cancel')
    action_item('[B]Automatikus felismerés – minden szolgáltatás[/B] (betanítás nélkül)','discover_all')
    action_item('Kimaradt kiegészítők kézi hozzáadása / eltávolítása','manual_sources')
    action_item('Mentés fájlba (átvitelhez másik dobozra)','backup')
    action_item('Visszaállítás mentésfájlból','restore')
    auto=discovery.auto_kinds(PROFILE); flags=source_flags(PROFILE)
    for r in sources():
        if 'filmio' in normalized(name(r)): prefix='Filmio • '
        else: prefix=''
        cfg=routes(PROFILE).get(r['addonid'],{})
        ng=sum(1 for k in cfg if genre_kind(k) and cfg[k])
        na=len(auto.get(r['addonid'],()))
        lang=source_lang(PROFILE,r['addonid'],name(r),flags)
        extra=('' if source_on(PROFILE,r['addonid'],'search',flags) else ', [COLOR red]keresésből kizárva[/COLOR]')+('' if source_on(PROFILE,r['addonid'],'lists',flags) else ', [COLOR red]listákból kizárva[/COLOR]')+('' if lang=='hu' else ', nyelv: '+dict(LANG_CHOICES).get(lang,lang))
        entry(prefix+name(r)+' – '+str(sum(bool(cfg.get(k)) for k in KINDS))+'/3 beállítva'+(', %d műfaj'%ng if ng else '')+(' (%d automatikus)'%na if na else '')+extra,'setup_source',aid=r['addonid'])
    finish()

LANG_CHOICES=[('hu','magyar'),('de','német'),('it','olasz'),('fr','francia'),('en','angol'),('es','spanyol'),('pl','lengyel'),('cs','cseh'),('sk','szlovák'),('ro','román'),('hr','horvát'),('sr','szerb'),('nl','holland'),('pt','portugál')]

def source_switches(aid,nm):
    flags=source_flags(PROFILE)
    on_s=source_on(PROFILE,aid,'search',flags); on_l=source_on(PROFILE,aid,'lists',flags)
    lang=source_lang(PROFILE,aid,nm,flags)
    action_item('Közös keresésben: '+('[COLOR lime]BE[/COLOR]' if on_s else '[COLOR red]KI[/COLOR]')+' (kattints az átváltáshoz)','flag',aid=aid,f='search')
    action_item('Listákban (friss, műfaj, év): '+('[COLOR lime]BE[/COLOR]' if on_l else '[COLOR red]KI[/COLOR]'),'flag',aid=aid,f='lists')
    action_item('A forrás nyelve: %s%s'%(dict(LANG_CHOICES).get(lang,lang),' (automatikus)' if not flags.get(aid,{}).get('lang') else '')+' – ezen a nyelven keres benne','flag_lang',aid=aid)

def flag_toggle(aid,f):
    set_source_flag(PROFILE,aid,f,not source_on(PROFILE,aid,f)); drop_all_results(); xbmc.executebuiltin('Container.Refresh')

def flag_lang(aid):
    nm=next((name(r) for r in sources() if r['addonid']==aid),aid)
    cur=source_lang(PROFILE,aid,nm)
    i=D.select('%s – milyen nyelvű címeket ad?'%nm,[l[1]+(' ✓' if l[0]==cur else '') for l in LANG_CHOICES])
    if i>=0:
        set_source_flag(PROFILE,aid,'lang',LANG_CHOICES[i][0]); drop_all_results(); xbmc.executebuiltin('Container.Refresh')

def setup_source(aid):
    cfg=routes(PROFILE).get(aid,{})
    auto=discovery.auto_kinds(PROFILE).get(aid,set())
    source_switches(aid,next((name(r) for r in sources() if r['addonid']==aid),aid))
    action_item('[B]Automatikus felismerés[/B] (betanítás nélkül)','discover',aid=aid)
    for k in KINDS:
        action_item(LABELS[k]+' – '+(('automatikusan felismerve' if k in auto else 'beállítva')+', újratanítás' if cfg.get(k) else 'betanítás'),'train',aid=aid,kind=k)
        if cfg.get(k): action_item(LABELS[k]+' – betanítás törlése','clear',aid=aid,kind=k)
    action_item(LABELS['search_shows']+' – '+('beállítva, újratanítás' if cfg.get('search_shows') else 'betanítás (ha az addonban a sorozatoknak saját keresője van)'),'train',aid=aid,kind='search_shows')
    if cfg.get('search_shows'): action_item(LABELS['search_shows']+' – betanítás törlése','clear',aid=aid,kind='search_shows')
    action_item(LABELS['year']+' – '+('beállítva, újratanítás' if cfg.get('year') else 'betanítás (két mintaévvel)'),'train',aid=aid,kind='year')
    if cfg.get('year'): action_item(LABELS['year']+' – betanítás törlése','clear',aid=aid,kind='year')
    ng=sum(1 for k in cfg if genre_kind(k) and cfg[k])
    entry('Műfaji menüpontok betanítása – %d beállítva'%ng,'setup_genres',aid=aid)
    action_item('Keresés kipróbálása ezen a szolgáltatáson','test_search',aid=aid)
    if any(cfg.values()):
        action_item('A szolgáltatás összes betanításának törlése','clear_all',aid=aid)
    finish()
def setup_genres(aid):
    cfg=routes(PROFILE).get(aid,{})
    for g in GENRES:
        k='genre:'+g
        action_item(g+' – '+('beállítva, újratanítás' if cfg.get(k) else 'betanítás'),'train',aid=aid,kind=k)
        if cfg.get(k): action_item(g+' – betanítás törlése','clear',aid=aid,kind=k)
    finish()

def clear_training(aid,kind=None):
    if not re.fullmatch(r'[A-Za-z0-9._-]+',aid or '') or (kind is not None and not valid_kind(kind)):
        finish(False); return
    cfg=read_json(PROFILE,'catalog_routes_v4.json',{})
    current=cfg.get(aid,{})
    if not isinstance(current,dict) or not (any(current.values()) if kind is None else current.get(kind)):
        notice('Nincs törölhető betanítás.'); finish(False); return
    src_label=next((name(r) for r in sources() if r['addonid']==aid),aid)
    target='az összes betanított menüpontot' if kind is None else 'a következő betanítást: '+label(kind)
    if not D.yesno(TITLE,src_label+' – Törlöd '+target+'? A többi szolgáltatás és a kedvencek megmaradnak.'):
        finish(False); return
    if kind is None: cfg.pop(aid,None)
    else:
        current.pop(kind,None)
        if not current: cfg.pop(aid,None)
    write_json(PROFILE,'catalog_routes_v4.json',cfg)
    discovery.mark_manual(PROFILE,aid,kind)
    try: pending=json.loads(WIN.getProperty(PENDING) or '{}')
    except ValueError: pending={}
    if pending.get('aid')==aid and (kind is None or pending.get('kind')==kind): cancel()
    D.notification(TITLE,'Betanítás törölve. Újra betanítható.')
    finish(False); xbmc.executebuiltin('Container.Refresh')

def train(aid,kind):
    r=next((x for x in sources() if x['addonid']==aid),None)
    if not r or not valid_kind(kind): notice('A szolgáltatás nem elérhető.'); finish(False); return
    if not WIN.getProperty(RUNNING): notice('A betanító szolgáltatás még nem fut. Indítsd újra a Kodit.'); finish(False); return
    if not D.yesno(TITLE,'Csak olyan szolgáltatáshoz állíts be menüpontot, amelyhez jogszerű hozzáférésed van. A program 5 percig figyeli a kiválasztott addon mappacímét; csak jóváhagyás után menti. Folytatod?'): finish(False); return
    tpl=kind in TEMPLATE_KINDS
    srch=kind in ('search','search_shows')
    term=D.input('Első mintakeresés' if srch else 'Első mintaév',defaultt=('tenger' if kind=='search' else 'doktor') if srch else '2015').strip() if tpl else ''
    if tpl and not term: finish(False); return
    if kind=='year' and not re.fullmatch(r'(19|20)\d\d',term): notice('Négyjegyű évszámot adj meg, például 2015.'); finish(False); return
    WIN.clearProperty(CANDIDATE)
    WIN.clearProperty(STATUS); WIN.clearProperty(LAST)
    WIN.setProperty(PENDING,json.dumps(dict({'aid':aid,'kind':kind,'term':term,'expires':time.time()+300}, **({'stage':1} if tpl else {}))))
    notice('A megnyíló szolgáltatásban '+(('keress rá a sorozatkeresőben pontosan erre: ' if kind=='search_shows' else 'keress rá pontosan erre: ')+term if srch else ('nyisd meg a(z) %s. év filmjeinek vagy sorozatainak listáját'%term if kind=='year' else ('nyisd meg a(z) „%s” műfaj listáját'%kind[6:] if genre_kind(kind) else 'nyisd meg a kívánt legfrissebb tartalmak listáját')))+'. Maradj a találati listán legalább 2 másodpercig, majd a Kodi főmenüjén át térj vissza a Magyar Streamhez. A Szolgáltatások menüben válaszd az első felkínált betanítási pontot. Ne indíts lejátszást közben.')
    finish(False); xbmc.executebuiltin('ActivateWindow(Videos,plugin://%s/,return)'%aid)
def cancel():
    WIN.clearProperty(PENDING); WIN.clearProperty(CANDIDATE); WIN.clearProperty(STATUS); WIN.clearProperty(LAST)

def observed_report(req,second_path,second_status,second_ok):
    def block(n,term,path,status,ok):
        return ('%d. minta: „%s”\nEredmény: %s\nMegfigyelt cím: %s'%(n,term,'felismerve' if ok else STATUS_MESSAGES.get(status,status),path or '(nem láttunk címet az addonon belül – nem a kiválasztott addonban kerestél, vagy túl gyorsan léptél vissza)'))
    hint=('\n\nMagyarázat: ha a keresőszó egyik megfigyelt címben sem szerepel, az addon a keresést a saját belső állapotában tartja, '
          'ezért kívülről nem indítható újra. Ezt a szolgáltatást a gyűjtő csak részlegesen, a betanított listákban tudja keresni. '
          'Ha a szó szerepel a címben, de mégsem sikerült, küldd el ezt a képernyőt a hibakereséshez.')
    return block(1,req.get('first_term',''),req.get('first_path',''),req.get('first_status',''),bool(req.get('first')))+'\n\n'+block(2,req.get('term',''),second_path,second_status,second_ok)+hint
def confirm():
    try: req=json.loads(WIN.getProperty(PENDING)); p=WIN.getProperty(CANDIDATE)
    except ValueError: notice('Nincs aktív betanítás.'); finish(False); return
    aid=req['aid']; kind=req['kind']
    if time.time()>req['expires']:
        notice('A betanítás ideje lejárt. Indítsd újra. A korábbi beállítások megmaradnak.'); cancel(); finish(False); return
    valid=safe_route(aid,p,kind in TEMPLATE_KINDS)
    status=WIN.getProperty(STATUS) or 'outside'
    reason=STATUS_MESSAGES.get(status,'Nem észleltünk menthető keresési útvonalat.')
    if kind in TEMPLATE_KINDS and req.get('stage')==1:
        if not valid:
            notice('Az első minta nem volt felismerhető. '+reason+' A második próbát ettől még elvégezheted. Két érvényes, egyező minta szükséges a mentéshez.')
        first=req['term']
        if kind=='year':
            second=D.input('Második, eltérő mintaév',defaultt='2020' if first!='2020' else '2010').strip()
            if second and not re.fullmatch(r'(19|20)\d\d',second): notice('Négyjegyű évszámot adj meg.'); finish(False); return
        else:
            d2=('avatar' if first.casefold()!='avatar' else 'tenger') if kind=='search' else ('dallas' if first.casefold()!='dallas' else 'doktor')
            second=D.input('Második, eltérő mintakeresés',defaultt=d2).strip()
        if not second: finish(False); return
        if second.casefold()==first.casefold() or second.casefold() in first.casefold() or first.casefold() in second.casefold():
            notice('Két egymástól eltérő, egymást nem tartalmazó keresőszót adj meg.'); finish(False); return
        req.update(stage=2,first=p if valid else '',first_status='captured' if valid else status,first_term=first,first_path=WIN.getProperty(LAST),term=second,expires=time.time()+300)
        WIN.clearProperty(PENDING); WIN.clearProperty(CANDIDATE); WIN.clearProperty(STATUS); WIN.clearProperty(LAST)
        WIN.setProperty(PENDING,json.dumps(req))
        notice(('Most nyisd meg az eredeti addonban a(z) %s. év listáját.'%second if kind=='year' else 'Most keress rá az eredeti addonban erre: '+second+'.')+' A találatok betöltése után várj legalább 2 másodpercet. Térj vissza a Magyar Stream Szolgáltatások menüjébe, és válaszd a két minta ellenőrzését akkor is, ha nem kaptál felismerési értesítést. Ne indíts lejátszást.')
        finish(False); xbmc.executebuiltin('ActivateWindow(Videos,plugin://%s/,return)'%aid); return
    if kind in TEMPLATE_KINDS and req.get('stage')==2:
        first=req.get('first','')
        first_valid=safe_route(aid,first,True)
        if not first_valid or not valid:
            first_reason='Felismerve.' if first_valid else STATUS_MESSAGES.get(req.get('first_status','outside'),'Nem menthető útvonal.')
            second_reason='Felismerve.' if valid else reason
            D.textviewer(TITLE+' – keresés betanítása nem sikerült',observed_report(req,WIN.getProperty(LAST),status,valid)+'\n\nNem mentettünk új keresőt, a korábbi beállítások megmaradnak.')
            cancel(); finish(False); xbmc.executebuiltin('Container.Refresh'); return
        if first!=p:
            D.textviewer(TITLE+' – a két minta eltér','A két minta nem ugyanazt a keresési sablont adta.\n\n1. sablon: %s\n2. sablon: %s\n\n'%(first,p)+observed_report(req,WIN.getProperty(LAST),status,valid)); cancel(); finish(False); xbmc.executebuiltin('Container.Refresh'); return
    if not valid:
        notice('A betanítás sikertelen. '+(reason if kind in TEMPLATE_KINDS else 'Nem észleltünk menthető mappacímet.')+' A korábban elmentett beállítások megmaradnak.'); cancel(); finish(False); return
    if D.yesno(TITLE,'Elmented a kiválasztott szolgáltatás megfigyelt menüpontját? ('+label(kind)+')'):
        cfg=routes(PROFILE); cfg.setdefault(aid,{})[kind]=[p]; write_json(PROFILE,'catalog_routes_v4.json',cfg)
        discovery.mark_manual(PROFILE,aid,kind)
        cancel(); D.notification(TITLE,'Menüpont elmentve'); xbmc.executebuiltin('Container.Refresh')
    finish(False)
# ---- TMDb browsing -----------------------------------------------------------

TMDBPAGES='magyarstream.v5.tmdbpages'
MEDIA_HU={'movie':'filmek','tv':'sorozatok'}

def tmdb_client():
    on,key,lang,_=tmdb_settings()
    if not on: notice('Ehhez TMDb-kulcs kell: Beállítások → TMDb.'); return None
    return tmdb.Client(key,lang)

def tmdb_cached(key,fn,ttl=6*3600):
    try: store=json.loads(WIN.getProperty(TMDBPAGES) or '{}')
    except ValueError: store={}
    hit=store.get(key)
    if isinstance(hit,dict) and time.time()-hit.get('t',0)<ttl: return hit['v']
    v=fn()
    store.pop(key,None); store[key]={'t':time.time(),'v':v}
    WIN.setProperty(TMDBPAGES,json.dumps(dict(list(store.items())[-40:]),ensure_ascii=False))
    return v

def tmdb_row(meta):
    return {'title':meta['title'],'year':meta.get('year',0),'kind':'tvshow' if meta['type']=='tv' else 'movie','tmdb':meta,
            'source':'tmdb','path':'','thumb':meta.get('poster',''),'plot':'','showtitle':'','season':-1,'episode':-1}

def tmdb_menu(m):
    entry('Népszerű most','tmdb_list',m=m,what='popular')
    entry('Felkapott a héten','tmdb_list',m=m,what='trending')
    entry('Legjobbra értékelt','tmdb_list',m=m,what='top_rated')
    if m=='movie':
        entry('Moziban most (Magyarország)','tmdb_list',m=m,what='now_playing')
        entry('Hamarosan a mozikban','tmdb_list',m=m,what='upcoming')
    else:
        entry('Most futó sorozatok','tmdb_list',m=m,what='on_the_air')
    entry('Év szerint','tmdb_years',m=m)
    entry('Műfaj szerint','tmdb_genres',m=m)
    entry('Eredeti nyelv szerint (pl. olasz, izlandi)','tmdb_codes',m=m,what='lang')
    entry('Gyártó ország szerint','tmdb_codes',m=m,what='country')
    finish(content='files')

def tmdb_codes(m,what):
    names=tmdb.LANGS if what=='lang' else tmdb.COUNTRIES
    seen=set()
    for code,nm in sorted(names.items(),key=lambda kv:normalized(kv[1])):
        if nm in seen: continue
        seen.add(nm); entry(nm[0].upper()+nm[1:],'tmdb_list',m=m,what=what,genre=code)
    finish(content='files')

def tmdb_years(m):
    now=time.localtime().tm_year
    for y in range(now+(1 if m=='movie' else 0),1919,-1): entry(str(y),'tmdb_list',m=m,what='year',year=str(y))
    finish(content='files')

def tmdb_genres(m):
    for g in GENRES:
        if g in tmdb.GENRE_IDS[m]: entry(g,'tmdb_list',m=m,what='genre',genre=g)
    finish(content='files')

def tmdb_list(m,what,page=1,year=0,genre=None):
    c=tmdb_client()
    if not c: finish(False); return
    key=json.dumps([m,what,page,year,genre,c.lang])
    try: items,pages=tmdb_cached(key,lambda: tmdb.browse(c,m,what,page,year,genre))
    except Exception as e:
        notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    seen=watch.watched_ids(PROFILE)
    for meta in items:
        r=tmdb_row(meta)
        ctx=[('Információ (leírás)','Action(Info)'),
             ('Hasonló címek','Container.Update('+url('tmdb_list',m=m,what='similar',genre=str(meta['id']))+')'),
             ('Szereplők és alkotók – további filmjeik','Container.Update('+url('cast',m=m,id=str(meta['id']))+')'),
             *account_ctx(m,meta['id']),
             ('Cím mentése a kedvencekhez','RunPlugin('+url('fav_add',title=meta['title'])+')')]
        if m=='tv': ctx.append(('Sorozat figyelése (értesítés új epizódról)','RunPlugin('+url('follow',title=meta['title'],tmdb=str(meta['id']))+')'))
        lab=display_label(r)+('  [COLOR grey]★ %.1f[/COLOR]'%meta['rating'] if meta.get('votes',0)>=20 else '')
        item(lab,url('tmdb_title',m=m,id=str(meta['id'])),True,row=r,context=ctx,watched=watch.group_id(r) in seen)
    if page<pages:
        entry('[COLOR grey]Következő oldal (%d / %d) »[/COLOR]'%(page+1,pages),'tmdb_list',m=m,what=what,page=str(page+1),year=str(year or ''),genre=genre or '')
    if not items and not WIDGET: action_item('[COLOR grey]Nincs találat ebben a listában.[/COLOR]','noop')
    finish(content='movies' if m=='movie' else 'tvshows')

def cast_menu(m,tid):
    c=tmdb_client()
    if not c: finish(False); return
    try: meta=tmdb_cached('d2:%s:%s:%s'%(m,tid,c.lang),lambda: c.details(m,int(tid)),ttl=7*86400)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    people=[(p,'') for p in meta.get('cast') or []]+[(p,' (%s)'%p['role'] if p.get('role') else '') for p in meta.get('makers') or []]
    for p,extra in people:
        if not p.get('pid'): continue
        lab=p['name']+(extra or (' – '+p['role'] if p.get('role') else ''))
        li_row={'title':p['name'],'kind':'movie','thumb':p.get('thumb',''),'plot':'','tmdb':{'poster':p.get('thumb',''),'fanart':meta.get('fanart','')}}
        item(lab,url('person',pid=str(p['pid'])),True,row=li_row)
    if not people: action_item('[COLOR grey]Nincs szereplőadat ehhez a címhez.[/COLOR]','noop')
    finish(content='files')

DEPT={'Acting':'színész','Directing':'rendező','Writing':'író','Production':'producer','Sound':'zene','Camera':'operatőr','Editing':'vágó','Creator':'alkotó'}

def people_search():
    c=tmdb_client()
    if not c: finish(False); return
    name_=D.input('Színész vagy alkotó neve').strip(); finish(False)
    if name_: xbmc.executebuiltin('Container.Update(%s)'%url('people',q=name_))

def people_view(q):
    c=tmdb_client()
    if not c: finish(False); return
    try: ps=tmdb_cached('ps:%s:%s'%(normalized(q),c.lang),lambda: tmdb.search_people(c,q),ttl=86400)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    for p in ps:
        lab=p['name']+(' – '+DEPT.get(p['dept'],p['dept'].lower()) if p['dept'] else '')+(' [COLOR grey](%s)[/COLOR]'%', '.join(p['known']) if p['known'] else '')
        item(lab,url('person',pid=str(p['pid'])),True,row={'title':p['name'],'kind':'movie','thumb':p['photo'],'plot':'Ismert: '+', '.join(p['known']),'tmdb':{'poster':p['photo']}})
    if not ps: action_item('[COLOR grey]Nincs ilyen nevű színész vagy alkotó a TMDb-ben.[/COLOR]','noop')
    finish(content='files')

def person_view(pid):
    c=tmdb_client()
    if not c: finish(False); return
    try: info,items=tmdb_cached('pe:%s:%s'%(pid,c.lang),lambda: tmdb.person(c,int(pid)),ttl=86400)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    head={'title':info['name'],'kind':'movie','plot':((info['born'][:4]+(', '+info['place'] if info['place'] else '')+'\n\n') if info['born'] else '')+info['bio'],
          'thumb':info['photo'],'tmdb':{'poster':info['photo']}}
    item('[B]%s[/B] – %d film és sorozat'%(info['name'],len(items)),url('noop'),False,row=head,context=[('Információ (életrajz)','Action(Info)')])
    seen=watch.watched_ids(PROFILE)
    for meta in items[:200]:
        r=tmdb_row(meta)
        lab=display_label(r)+(' [sorozat]' if meta['type']=='tv' else '')+(' – [COLOR grey]%s[/COLOR]'%meta['credit'] if meta.get('credit') else '')
        item(lab,url('tmdb_title',m=meta['type'],id=str(meta['id'])),True,row=r,watched=watch.group_id(r) in seen,
             context=[('Információ (leírás)','Action(Info)'),('Szereplők és alkotók','Container.Update('+url('cast',m=meta['type'],id=str(meta['id']))+')')])
    finish(content='movies')

# ---- seasons and episodes ----------------------------------------------------

def show_meta(tid):
    c=tmdb_client()
    if not c: return None,None
    try: return c,tmdb_cached('d2:tv:%s:%s'%(tid,c.lang),lambda: c.details('tv',int(tid)),ttl=7*86400)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); return None,None

def ep_row(meta,s,e,ep=None):
    ep=ep or {}
    return {'title':ep.get('name') or '','kind':'episode','showtitle':meta['title'],'season':s,'episode':e,'year':int(ep['air'][:4]) if ep.get('air','')[:4].isdigit() else 0,
            'plot':ep.get('plot',''),'thumb':ep.get('still',''),'tmdb':meta,'source':'tmdb','path':''}

def seasons_view(tid):
    c,meta=show_meta(tid)
    if not meta: finish(False); return
    try: ss=tmdb_cached('ss:%s:%s'%(tid,c.lang),lambda: tmdb.seasons(c,int(tid)))
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    seen=watch.watched_ids(PROFILE)
    for s in ss:
        r={'title':s['name'],'kind':'season','showtitle':meta['title'],'season':s['n'],'plot':s['plot'] or meta.get('plot',''),'thumb':s['poster'],
           'tmdb':dict(meta,poster=s['poster'] or meta.get('poster',''))}
        done=sum(1 for e in range(1,s['episodes']+1) if watch.group_id(ep_row(meta,s['n'],e)) in seen)
        lab='%s (%d rész%s)'%(s['name'],s['episodes'],', '+s['air'][:4] if s['air'] else '')+(' – [COLOR grey]%d megnézve[/COLOR]'%done if done else '')
        item(lab,url('season',id=str(tid),s=str(s['n'])),True,row=r)
    finish(content='seasons')

def season_view(tid,n):
    c,meta=show_meta(tid)
    if not meta: finish(False); return
    try: eps=tmdb_cached('se:%s:%s:%s'%(tid,n,c.lang),lambda: tmdb.season(c,int(tid),int(n)))
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    seen=watch.watched_ids(PROFILE); today=time.strftime('%Y-%m-%d')
    for ep in eps:
        r=ep_row(meta,int(n),ep['e'],ep)
        future=ep['air'] and ep['air']>today
        lab='S%02dE%02d – %s'%(int(n),ep['e'],ep['name'])+(' [COLOR grey](adásba kerül: %s)[/COLOR]'%ep['air'] if future else '')
        item(lab,url('episode',id=str(tid),s=str(n),e=str(ep['e'])),True,row=r,watched=watch.group_id(r) in seen)
    finish(content='episodes')

def is_show_row(r,meta,names):
    tm=r.get('tmdb') or {}
    if tm.get('id') and tm.get('type')=='tv': return tm['id']==meta['id']
    ct=clean_title(r.get('showtitle') or r.get('title',''))
    return any(ct==n or ct.startswith(n+' ') for n in names)

def dive_for_episode(folder_row,s,e):
    """Series folder -> season folder -> episode (at most a few listings)."""
    aid=folder_row['source']; src=folder_row['source_name']
    def ls(path):
        try: files=rpc('Files.GetDirectory',{'directory':path,'media':'video','properties':core.PROPS,'limits':{'start':0,'end':300}}).get('files')
        except Exception: return []
        return [x for x in (remote_row(aid,src,v,'search') for v in files or []) if x]
    def pick(rows):
        hits=[r for r in rows if not r['folder'] and row_episode(r)==(s,e)]
        if hits: return hits
        for r in rows:
            m=EP_ONLY.search(strip_tags(r['title']))
            if not r['folder'] and m and int(m.group(1) or m.group(2))==e and not episode_numbers(r['title']): return [r]
        return []
    top=ls(folder_row['path'])
    hits=pick(top)
    if hits: return hits
    for r in top:
        if not r['folder']: continue
        t=strip_tags(r['title']); m=SEASON_ONLY.search(t)
        if (m and int(m.group(1) or m.group(2))==s) or (r.get('season')==s):
            return pick(ls(r['path']))
    return []

def episode_candidates(meta,s,e):
    names={clean_title(meta.get('title','')),clean_title(meta.get('original',''))}; names.discard('')
    eps=[]; folders=[]
    for term in [meta['title']]+([meta['original']] if meta.get('original') and clean_title(meta['original'])!=clean_title(meta['title']) else []):
        rows,_,_,_=cached_collect('search',term,progress_heading='Keresés a forrásokban: '+term)
        for r in rows:
            if not is_show_row(r,meta,names): continue
            ne=row_episode(r)
            if ne==(s,e) and not r['folder']: eps.append(r)
            elif r['folder'] and ne is None: folders.append(r)
        if eps: break
    if len(eps)<2 and folders:      # look inside series folders too: more sources to fall back on
        prog=Progress('Epizód keresése a sorozatok mappáiban...')
        try:
            for f in folders[:3]:
                if prog.iscanceled(): break
                prog.update(0,f['source_name'])
                eps.extend(dive_for_episode(f,s,e))
        finally: prog.close()
    out=[]; seen=set()
    for r in eps:
        if (r['source'],r['path']) in seen: continue
        seen.add((r['source'],r['path']))
        out.append(dict(r,kind='episode',season=s,episode=e,showtitle=meta['title'],tmdb=meta))
    return out,folders

def episode_view(tid,s,e):
    c,meta=show_meta(tid)
    if not meta: finish(False); return
    try: eps=tmdb_cached('se:%s:%s:%s'%(tid,s,c.lang),lambda: tmdb.season(c,int(tid),int(s)))
    except Exception: eps=[]
    ep=next((x for x in eps if x['e']==e),None)
    head=ep_row(meta,s,e,ep)
    item('[B]%s – S%02dE%02d%s[/B]'%(meta['title'],s,e,' – '+ep['name'] if ep and ep['name'] else ''),url('noop'),False,row=head,context=[('Információ','Action(Info)')])
    cands,folders=episode_candidates(meta,s,e)
    state=watch.load_state(PROFILE)
    if cands:
        key=group_key_hash(cands); remember_groups({key:cands})
        g0=state.get(watch.group_id(head),{})
        if g0.get('pos') and not g0.get('watched'):
            item('[B]Folytatás %s-tól a legjobb forrásból[/B]'%fmt_time(g0['pos']),url('play_best',key=key,resume='1'),False,row=head)
        item('[B]Lejátszás a legjobb forrásból[/B]',url('play_best',key=key),False,row=head)
        for i,r in enumerate(cands):
            item('Lejátszás: %s – %s%s'%(r['source_name'],strip_tags(r['title']),tag_label(r)),url('play',key=key,i=str(i)),False,row=dict(r,plot=head['plot'],thumb=head['thumb'] or r.get('thumb','')))
    else:
        action_item('[COLOR grey]Ezt a részt nem találtam meg közvetlenül a forrásaidban.[/COLOR]','noop')
    for f in folders[:5]:
        item('Sorozat megnyitása: %s – %s%s'%(f['source_name'],strip_tags(f['title']),tag_label(f)),f['path'],True,row=dict(f,tmdb=meta))
    if ep: entry('Következő rész: S%02dE%02d'%(s,e+1),'episode',id=str(tid),s=str(s),e=str(e+1))
    entry('Keresés az összes találattal: '+meta['title'],'search',term=meta['title'])
    finish(content='episodes')

def episode_play(tid,s,e,allow_next_season=False):
    """Find this episode (or the next season's first) and play the best source."""
    c,meta=show_meta(tid)
    if not meta: return
    cands,_=episode_candidates(meta,s,e)
    if not cands and allow_next_season:
        cands,_=episode_candidates(meta,s+1,1)
    if cands: play_best(cands)
    else: D.notification(TITLE,'A következő részt nem találtam a forrásaidban: %s S%02dE%02d'%(meta['title'],s,e),time=6000)

# ---- recommendations and TMDb account --------------------------------------------

ACCOUNT_FILE='tmdb_account.json'

def account():
    a=read_json(PROFILE,ACCOUNT_FILE,{})
    return a if isinstance(a,dict) and a.get('session') and a.get('id') else None

def tmdb_link():
    c=tmdb_client()
    if not c: return
    user=D.input('TMDb felhasználónév').strip()
    if not user: return
    pw=D.input('TMDb jelszó (nem tárolódik)',option=xbmcgui.ALPHANUM_HIDE_INPUT).strip()
    if not pw: return
    try: session,aid,uname=tmdb.login(c,user,pw)
    except Exception as e:
        D.ok(TITLE,'A bejelentkezés nem sikerült (%s). Ellenőrizd a felhasználónevet és a jelszót a themoviedb.org oldalon.'%type(e).__name__); return
    write_json(PROFILE,ACCOUNT_FILE,{'session':session,'id':aid,'user':uname})
    D.ok(TITLE,'Összekapcsolva: %s. A Megnézendő lista a főmenüben jelenik meg. A jelszót a bővítmény nem tárolja.'%uname)

def tmdb_unlink():
    if D.yesno(TITLE,'Leválasztod a TMDb-fiókot? A fiókodban semmi nem változik.'):
        write_json(PROFILE,ACCOUNT_FILE,{}); D.notification(TITLE,'TMDb-fiók leválasztva')

def account_ctx(m,tid):
    if not account(): return []
    return [('Hozzáadás a TMDb megnézendő listához','RunPlugin('+url('wl_set',m=m,id=str(tid),on='1')+')')]

def tmdb_watchlist_view():
    c=tmdb_client(); a=account()
    if not c or not a: finish(False); return
    try: items=tmdb.watchlist(c,int(a['id']),a['session'])
    except Exception as e: notice('A TMDb-lista most nem érhető el (%s).'%type(e).__name__); finish(False); return
    seen=watch.watched_ids(PROFILE)
    for meta in items:
        r=tmdb_row(meta)
        item(display_label(r)+(' [sorozat]' if meta['type']=='tv' else ''),url('tmdb_title',m=meta['type'],id=str(meta['id'])),True,row=r,watched=watch.group_id(r) in seen,
             context=[('Információ (leírás)','Action(Info)'),('Eltávolítás a megnézendő listából','RunPlugin('+url('wl_set',m=meta['type'],id=str(meta['id']),on='0')+')')])
    if not items: action_item('[COLOR grey]A megnézendő listád üres. A themoviedb.org oldalon vagy itt a helyi menüből adhatsz hozzá címet.[/COLOR]','noop')
    finish(content='movies')

def recommended_view():
    c=tmdb_client()
    if not c: finish(False); return
    state=watch.load_state(PROFILE); seeds=[]; exclude=set()
    for gid,e in sorted(state.items(),key=lambda kv:-kv[1].get('t',0)):
        m=(e.get('row') or {}).get('tmdb') or {}
        if not m.get('id'):
            mm=re.match(r'tmdb:(movie|tv):(\d+)$',gid)
            if mm: m={'type':mm.group(1),'id':int(mm.group(2))}
        if m.get('id') and m.get('type') in ('movie','tv'):
            k=(m['type'],int(m['id']))
            if k not in exclude: exclude.add(k); seeds.append(k)
    if not seeds:
        notice('Még nincs megnézett film vagy sorozat, amiből ajánlani tudnék. Nézz meg valamit a gyűjtőből, és itt megjelennek a hozzá hasonlók.'); finish(False); return
    try: items=tmdb_cached('rec:%s:%s'%(json.dumps(seeds[:6]),c.lang),lambda: tmdb.recommend(c,seeds,exclude),ttl=12*3600)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    for meta in items:
        r=tmdb_row(meta)
        item(display_label(r)+(' [sorozat]' if meta['type']=='tv' else '')+('  [COLOR grey]★ %.1f[/COLOR]'%meta['rating'] if meta.get('votes',0)>=20 else ''),
             url('tmdb_title',m=meta['type'],id=str(meta['id'])),True,row=r,context=[('Információ (leírás)','Action(Info)')]+account_ctx(meta['type'],meta['id']))
    finish(content='movies')

def matching_groups(rows,meta):
    """Groups from a source search that are this TMDb title."""
    names={clean_title(meta.get('title','')),clean_title(meta.get('original',''))}; names.discard('')
    out=[]
    for g in group(rows):
        hit=False
        for r in g:
            m=r.get('tmdb') or {}
            if m.get('id') and meta.get('id'):
                if m.get('id')==meta['id'] and m.get('type')==meta['type']: hit=True
                continue
            ct=clean_title(r.get('showtitle') if r.get('kind')=='episode' and r.get('showtitle') else r.get('title',''))
            y=row_year(r)
            if ct in names and (not y or not meta.get('year') or abs(y-meta['year'])<=1): hit=True
        if hit: out.append(g)
    return out

def tmdb_title(m,tid):
    c=tmdb_client()
    if not c: finish(False); return
    try: meta=tmdb_cached('d:%s:%s:%s'%(m,tid,c.lang),lambda: c.details(m,int(tid)),ttl=7*86400)
    except Exception as e: notice('A TMDb most nem érhető el (%s).'%type(e).__name__); finish(False); return
    r0=tmdb_row(meta)
    rating=('  ★ %.1f'%meta['rating']) if meta.get('votes',0)>=20 else ''
    item('[B]%s[/B]%s'%(display_label(r0),rating),url('noop'),False,row=r0,context=[('Információ (leírás, szereplők)','Action(Info)')])
    entry('Szereplők és alkotók – további filmjeik','cast',m=m,id=str(meta['id']))
    rows,_,_,_=cached_collect('search',meta['title'],progress_heading='Keresés a forrásokban: '+meta['title'])
    groups=matching_groups(rows,meta)
    if not groups and meta.get('original') and clean_title(meta['original'])!=clean_title(meta['title']):
        rows,_,_,_=cached_collect('search',meta['original'],progress_heading='Keresés eredeti címmel: '+meta['original'])
        groups=matching_groups(rows,meta)
    if groups:
        g=[dict(r,tmdb=r.get('tmdb') or meta) for gg in groups for r in gg]
        key=group_key_hash(g); remember_groups({key:g})
        enabled={s['addonid'] for s in sources()}
        state=watch.load_state(PROFILE)
        for i,r in enumerate(g):
            if r['source']!='local' and not (r['source'] in enabled and safe_route(r['source'],r['path'])): continue
            where=r['source_name']+' – '+strip_tags(r['title'])+(' (%d)'%r['year'] if r.get('year') else '')
            if r['folder']: item('Megnyitás: '+where,r['path'],True,row=r); continue
            e=state.get(watch.group_id(r),{})
            if e.get('pos') and not e.get('watched') and e.get('source')==r['source']:
                item('Folytatás %s-tól: %s'%(fmt_time(e['pos']),where),url('play',key=key,i=str(i),resume='1'),False,row=r)
            item('Lejátszás: '+where,url('play',key=key,i=str(i)),False,row=r,watched=bool(e.get('watched')))
    else:
        action_item('[COLOR grey]A telepített forrásaidban nem találtam meg.[/COLOR]','noop')
    try: prov=tmdb_cached('p:%s:%s'%(m,tid),lambda: tmdb.providers(c,m,int(tid)),ttl=86400)
    except Exception: prov={}
    for kind_,names in prov.items():
        action_item('[COLOR grey]Hivatalosan (HU) – %s: %s[/COLOR]'%(kind_,', '.join(names)),'noop')
    entry('Hasonló címek','tmdb_list',m=m,what='similar',genre=str(meta['id']))
    entry('Keresés az összes találattal: '+meta['title'],'search',term=meta['title'])
    if m=='tv':
        entry('[B]Évadok és epizódok[/B]','seasons',id=str(meta['id']))
        action_item('Sorozat figyelése (értesítés új epizódról)','follow',title=meta['title'],tmdb=str(meta['id']))
    finish(content='movies' if m=='movie' else 'episodes')

# ---- automatic discovery ----------------------------------------------------

def kind_label(kind):
    return {'search':'Keresés (a korábbi keresésekből)','year':'Év szerinti lista'}.get(kind) or label(kind)

def run_discovery(srcs):
    prog=Progress('Menük felismerése...'); props=[]; empty=[]
    try:
        for i,r in enumerate(srcs):
            if prog.iscanceled(): break
            prog.update(int(i*100/max(1,len(srcs))),name(r)+' – menük átnézése')
            try: found,_=discovery.discover(r['addonid'],rpc,prog)
            except Exception as e:
                xbmc.log('%s: felismerési hiba %s: %s'%(ID,r['addonid'],e),xbmc.LOGWARNING); found={}
            pr=discovery.proposals(PROFILE,r['addonid'],found)
            if pr: props.extend((r,)+x for x in pr)
            elif not found: empty.append(name(r))
    finally: prog.close()
    if not props:
        notice('Nem találtam új, menthető menüpontot.'+('\n\nSemmit sem ismertem fel itt: '+', '.join(empty) if empty else '')+'\n\nEzeknél a kézi betanítás segít (Szolgáltatások → addon).')
        return
    labels=['%s: %s  ←  %s'%(name(r),kind_label(k),crumb) for r,k,p,crumb in props]
    chosen=D.multiselect('Felismert menüpontok – a kijelöltek mentésre kerülnek',labels,preselect=list(range(len(props))))
    if not chosen: return
    by={}
    for i in chosen:
        r,k,p,crumb=props[i]; by.setdefault(r['addonid'],[]).append((k,p,crumb))
    for aid,items in by.items(): discovery.save(PROFILE,aid,items)
    drop_all_results()
    msg='%d menüpont elmentve.'%len(chosen)
    if empty: msg+='\n\nNem ismertem fel semmit: '+', '.join(empty)+'. Ezeknél a kézi betanítás segít.'
    if not any(k=='search' for _,k,_,_ in props):
        msg+='\n\nA keresés csak azoknál az addonoknál ismerhető fel magától, amelyek elmentik a korábbi kereséseket. A többinél a gyűjtő a friss listákban keres, vagy kézzel betanítható.'
    notice(msg)

# ---- lists ------------------------------------------------------------------

def fmt_time(s):
    s=int(s or 0); return '%d:%02d:%02d'%(s//3600,s%3600//60,s%60) if s>=3600 else '%d:%02d'%(s//60,s%60)

def display_label(r):
    m=r.get('tmdb') or {}
    if r.get('kind')=='episode' and r.get('showtitle'):
        show=m.get('title') or r['showtitle']; ep=strip_tags(r['title'])
        ep=re.sub(r'(?i)\bs\d{1,2}\s*e\d{1,3}\b','',ep).strip(' -–|')
        if clean_title(ep).startswith(clean_title(r['showtitle'])) or clean_title(ep).startswith(clean_title(show)): ep=''
        s='%s – S%02dE%02d'%(show,max(0,r.get('season',0)),max(0,r.get('episode',0)))+(' – '+ep if ep else '')
    else:
        s=m.get('title') or strip_tags(r['title'])
    y=row_year(r)
    if y and r.get('kind')!='episode': s+=' (%s)'%y
    return s

def is_series(r):
    m=r.get('tmdb') or {}
    return r.get('kind') in ('episode','season','tvshow') or m.get('type')=='tv'

def series_title(r):
    m=r.get('tmdb') or {}
    return m.get('title') if m.get('type')=='tv' and m.get('title') else (r.get('showtitle') or strip_tags(r.get('title','')))

def group_context(g):
    r=g[0]; m=r.get('tmdb') or {}; gid=watch.group_id(r)
    ctx=[('Információ (leírás, szereplők)','Action(Info)'),
         ('Cím mentése a kedvencekhez','RunPlugin('+url('fav_add',title=r.get('showtitle') or display_label(r))+')')]
    if m.get('id'): ctx.insert(1,('Szereplők és alkotók – további filmjeik','Container.Update('+url('cast',m=m['type'],id=str(m['id']))+')'))
    if m.get('id') and m.get('type')=='tv': ctx.insert(1,('Évadok és epizódok','Container.Update('+url('seasons',id=str(m['id']))+')'))
    if m.get('id'): ctx.extend(account_ctx(m['type'],m['id']))
    if is_series(r):
        ctx.append(('Sorozat figyelése (értesítés új epizódról)','RunPlugin('+url('follow',title=series_title(r),tmdb=str(m.get('id') or '') if m.get('type')=='tv' else '')+')'))
    ctx.append(('Megjelölés megnézettként','RunPlugin('+url('mark',gid=gid,w='1',title=display_label(r))+')'))
    ctx.append(('Megjelölés nem megnézettként','RunPlugin('+url('mark',gid=gid,w='0',title=display_label(r))+')'))
    return ctx

def remember_groups(data):
    try: old=json.loads(WIN.getProperty(CACHE) or '{}')
    except ValueError: old={}
    for key in data: old.pop(key,None)
    old.update(data); WIN.setProperty(CACHE,json.dumps(dict(list(old.items())[-600:]),ensure_ascii=False))

def group_key_hash(g):
    return hashlib.sha256(json.dumps([(r['source'],r['path']) for r in g],ensure_ascii=False).encode()).hexdigest()[:24]

def show_groups(rows,report,refresh_key=None,rank=None,content='movies',deeper=None,more=False,query=''):
    all_groups=group(rows)
    scores=None
    if rank:
        # a German or Italian source's title counts too, when it is the same film
        flags=source_flags(PROFILE); used={source_lang(PROFILE,x['source'],'',flags) for g in all_groups for x in g if x['source']!='local'}
        alt=[t for code,t in core.translated_titles(rank).items() if code in used and code!='hu'] if used-{'hu'} else []
        scores=[max([relevance(g,rank)]+[relevance(g,t) for t in alt]) for g in all_groups]
        if core.setting('search_order','Újabbak elöl')=='Legjobb egyezés elöl':
            key=lambda i:-scores[i]
        else:   # title matches first, newest to oldest; then the rest, also newest first
            key=lambda i:(scores[i]==0,-max(row_year(r) for r in all_groups[i]),-scores[i])
        order=sorted(range(len(all_groups)),key=key)
        all_groups=[all_groups[i] for i in order]; scores=[scores[i] for i in order]
    groups=all_groups[:500]; data={}; separated=False
    if len(all_groups)>500: report=report+["Az első 500 tétel látható; a lista korlátozott."]
    seen=watch.watched_ids(PROFILE)
    for gi,g in enumerate(groups):
        if scores and not separated and scores[gi]==0:
            separated=True
            if gi>0 and not WIDGET: action_item('[COLOR grey]— Egyéb találatok: a címben nem szerepel a keresett szó —[/COLOR]','noop')
        key=group_key_hash(g); data[key]=g
        r=g[0]; n=len(set(x['source'] for x in g))
        tags={audio_tag(x) for x in g}
        mark=(' [COLOR lime]SZ[/COLOR]' if 'szinkron' in tags else '')+(' [COLOR yellow]F[/COLOR]' if 'felirat' in tags else '')
        item(display_label(r)+mark+(' [%d forrás]'%n if n>1 else ''),url('detail',key=key,more='1' if more else '',q=query),row=r,context=group_context(g),watched=watch.group_id(r) in seen)
    remember_groups(data)
    if any(audio_tag(x) for g in groups for x in g):
        report=['Jelölések: SZ = van szinkronos forrás, F = van feliratos forrás (a forrás címe vagy leírása alapján; ahol nincs jelölés, ott a forrás nem adta meg).']+list(report)
    if not WIDGET:
        if deeper: item('[B]Több találat – mélyebb keresés[/B] (több oldal addononként, lassabb)',deeper)
        action_item('Összesítés – %d tétel'%len(groups),'report',text='\n'.join(report))
        if refresh_key and any((r.get('tmdb') or {}).get('lang') for r in rows):
            entry('Szűrés nyelv vagy ország szerint','facets',key=refresh_key)
        if refresh_key: action_item('Lista frissítése (újbóli lekérés)','refresh',key=refresh_key)
        if not groups: entry('Szolgáltatások beállítása','setup')
    finish(content=content)

CONTENT={'search_deep':'movies','movies':'movies','shows':'tvshows','both':'movies','search':'movies','genre_movies':'movies','genre_shows':'tvshows','year_movies':'movies','year_shows':'tvshows'}

def show_cached(kind,term=None,only=None):
    heading=None if WIDGET else {'search':'Keresés...'}.get(kind,'Lista lekérése...')
    rows,report,key,cached=cached_collect(kind,term,only,progress_heading=heading)
    show_groups(rows,report,refresh_key=key,rank=term if kind in ('search','search_deep') else None,content=CONTENT.get(kind,'movies'),more=True,query=term if kind in ('search','search_deep') else '',
                deeper=url('search',term=term,deep='1') if kind=='search' and not only else None)
    return cached

def stored_list(key):
    hit=core._store().get(key)
    return (hit['rows'],hit['report']) if isinstance(hit,dict) else (None,None)

def group_facets(g):
    langs=set(); countries=set()
    for r in g:
        m=r.get('tmdb') or {}
        if m.get('lang'): langs.add(m['lang'])
        countries.update(m.get('countries') or [])
    return langs,countries

def facets(key):
    rows,_=stored_list(key)
    if rows is None: notice('A lista lejárt. Térj vissza, és frissítsd.'); finish(False); return
    lc={}; cc={}; none=0
    for g in group(rows):
        langs,countries=group_facets(g)
        if not langs and not countries: none+=1
        for l in langs: lc[l]=lc.get(l,0)+1
        for c in countries: cc[c]=cc.get(c,0)+1
    for l,n in sorted(lc.items(),key=lambda kv:-kv[1]):
        entry('Nyelv: %s (%d)'%(tmdb.LANGS.get(l,l),n),'facet',key=key,f='lang:'+l)
    for c,n in sorted(cc.items(),key=lambda kv:-kv[1]):
        entry('Ország: %s (%d)'%(tmdb.COUNTRIES.get(c,c),n),'facet',key=key,f='country:'+c)
    if none: action_item('[COLOR grey]%d tételnél nincs TMDb-adat, ezek a szűrésben nem szerepelnek.[/COLOR]'%none,'noop')
    finish(content='files')

def facet(key,f):
    rows,report=stored_list(key)
    if rows is None: notice('A lista lejárt. Térj vissza, és frissítsd.'); finish(False); return
    typ,_,code=f.partition(':')
    keep=[]
    for g in group(rows):
        langs,countries=group_facets(g)
        if (typ=='lang' and code in langs) or (typ=='country' and code in countries): keep.extend(g)
    try: kind,term,_=json.loads(key)
    except ValueError: kind,term='',''
    show_groups(keep,['Szűrve: '+(tmdb.LANGS.get(code,code) if typ=='lang' else tmdb.COUNTRIES.get(code,code))]+list(report or []),
                rank=term if kind in ('search','search_deep') else None,content=CONTENT.get(kind,'movies'),more=True,query=term if kind in ('search','search_deep') else '')

def load_group(key):
    try: return json.loads(WIN.getProperty(CACHE) or '{}').get(key,[])
    except ValueError: return []

def add_more_sources(key,g,query=''):
    """Genre, year and latest lists only show the sources the title came from.
    Ask every add-on that has a trained search for the same title and add what matches."""
    rep=g[0]
    if rep.get('kind')=='episode': return g,0
    cfg=routes(PROFILE)
    if not any(c.get('search') or c.get('search_shows') for c in cfg.values()): return g,0
    m=rep.get('tmdb') or {}
    term=m.get('title') or tmdb.query_title(rep.get('showtitle') or rep.get('title',''))
    if not term: return g,0
    # opened from a word search: search again only if the title is not the word itself
    if query and clean_title(term)==clean_title(query): return g,0
    meta={'id':m.get('id'),'type':m.get('type'),'title':term,'original':m.get('original',''),'year':row_year(rep)}
    rows,_,_,_=cached_collect('search',term,progress_heading='További források keresése: '+term)
    have={(r['source'],r['path']) for r in g}; added=[]
    for gg in matching_groups(rows,meta):
        for r in gg:
            if (r['source'],r['path']) in have: continue
            have.add((r['source'],r['path'])); added.append(dict(r,tmdb=r.get('tmdb') or rep.get('tmdb')))
    if added:
        g=g+added; remember_groups({key:g})
    return g,len(added)

def detail(key,more=False,query=''):
    g=load_group(key)
    if not g: notice('A lista lejárt. Térj vissza, és frissítsd a listát.'); finish(False); return
    added=0
    if more and core.setting_bool('auto_more',True):
        try: g,added=add_more_sources(key,g,query)
        except Exception as e: xbmc.log('%s: további források keresése: %s'%(ID,e),xbmc.LOGWARNING)
    enabled={r['addonid'] for r in sources()}
    state=watch.load_state(PROFILE)
    rep=g[0]
    n_play=len(playable(g))
    if n_play:
        e0=state.get(watch.group_id(dict(rep)),{})
        if e0.get('pos') and not e0.get('watched'):
            item('[B]Folytatás %s-tól a legjobb forrásból[/B]'%fmt_time(e0['pos']),url('play_best',key=key,resume='1'),False,row=rep)
        item('[B]Lejátszás a legjobb forrásból[/B]'+(' (ha nem indul, jön a következő)' if n_play>1 else ''),url('play_best',key=key),False,row=rep)
    pref=core.setting('audio_pref','Szinkron elöl')
    pairs=list(enumerate(g)); ordered=source_order([r for _,r in pairs],pref)
    pos_of={id(r):i for i,r in pairs}
    for r in ordered:
        i=pos_of[id(r)]
        if r['source']!='local' and not (r['source'] in enabled and safe_route(r['source'],r['path'])): continue
        info=dict(r); info.setdefault('tmdb',rep.get('tmdb'))
        where=r['source_name']+' – '+strip_tags(r['title'])+(' (%d)'%r['year'] if r.get('year') else '')+tag_label(r)
        if r['folder']:
            item('Megnyitás: '+where,r['path'],True,row=info)
            continue
        e=state.get(watch.group_id(info),{})
        if e.get('pos') and not e.get('watched') and e.get('source')==r['source']:
            item('Folytatás %s-tól: %s'%(fmt_time(e['pos']),where),url('play',key=key,i=str(i),resume='1'),False,row=info)
        item('Lejátszás: '+where,url('play',key=key,i=str(i)),False,row=info,watched=bool(e.get('watched')))
    if added: action_item('[COLOR grey]+%d forrás a betanított keresőkből[/COLOR]'%added,'noop')
    if (rep.get('tmdb') or {}).get('id'):
        if rep['tmdb'].get('type')=='tv': entry('[B]Évadok és epizódok[/B] (TMDb)','seasons',id=str(rep['tmdb']['id']))
        entry('Szereplők és alkotók – további filmjeik','cast',m=rep['tmdb']['type'],id=str(rep['tmdb']['id']))
    action_item('Cím mentése a kedvencekhez','fav_add',title=rep.get('showtitle') or display_label(rep))
    if is_series(rep):
        m=rep.get('tmdb') or {}
        action_item('Sorozat figyelése (értesítés új epizódról)','follow',title=series_title(rep),tmdb=str(m.get('id') or '') if m.get('type')=='tv' else '')
    finish(content='movies' if not is_series(rep) else 'episodes')

def playback_row(r):
    """What the player's info screen should show (TMDb plot, cast, posters)."""
    m=dict(r.get('tmdb') or {})
    if m.get('cast'): m['cast']=m['cast'][:8]
    out={k:r.get(k) for k in ('title','year','kind','showtitle','season','episode','plot','thumb','genre')}
    out['tmdb']=m      # no dict | dict: Kodi 19 runs Python 3.8
    return out

def make_info(r,resume_pos=0):
    """What the service needs to track this playback (progress, info screen, fallback)."""
    info={k:r.get(k) for k in ('title','year','thumb','path','source','source_name','kind','showtitle','season','episode','local_id')}
    m=r.get('tmdb') or {}
    info['title']=display_label(r); info['fanart']=m.get('fanart',''); info['thumb']=m.get('poster') or r.get('thumb','')
    info['gid']=watch.group_id(r); info['resume']=int(resume_pos or 0)
    info['row']=playback_row(r)
    return info

def start_playback(r,resume_pos=0):
    playback.launch([make_info(r,resume_pos)])

def playable(g):
    enabled={s['addonid'] for s in sources()}
    return [r for r in g if not r.get('folder') and (r['source']=='local' or (r['source'] in enabled and safe_route(r['source'],r['path'])))]

def play_best(g,resume=False):
    """Best source first; if it does not start, the service tries the next one."""
    rows=source_order(playable(g),core.setting('audio_pref','Szinkron elöl'))
    if not rows: notice('Nincs közvetlenül lejátszható forrás. Nyisd meg a sorozatot vagy a mappát az adatlapon.'); return
    rep=g[0]; state=watch.load_state(PROFILE)
    pos=state.get(watch.group_id(dict(rows[0],tmdb=rows[0].get('tmdb') or rep.get('tmdb'))),{}).get('pos',0) if resume else 0
    playback.launch([make_info(dict(r,tmdb=r.get('tmdb') or rep.get('tmdb')),pos) for r in rows[:6]])

def tag_label(r):
    t=audio_tag(r)
    return {'szinkron':' [COLOR lime][SZINKRON][/COLOR]','felirat':' [COLOR yellow][FELIRAT][/COLOR]'}.get(t,'')

def play(key,i,resume=False):
    g=load_group(key)
    try: r=g[int(i)]
    except (ValueError,IndexError,TypeError): notice('A lista lejárt. Térj vissza, és frissítsd a listát.'); finish(False); return
    if not r.get('tmdb') and g: r=dict(r,tmdb=g[0].get('tmdb'))
    pos=watch.load_state(PROFILE).get(watch.group_id(r),{}).get('pos',0) if resume else 0
    finish(False); start_playback(r,pos)

def resume_menu():
    rows=[]
    for gid,e in watch.in_progress(PROFILE):
        left=' – még %s'%fmt_time(e['total']-e['pos']) if e.get('total') else ''
        r={'title':e.get('title',''),'thumb':e.get('thumb',''),'kind':e.get('kind') or 'movie','year':0,'plot':'Folytatás %s-tól (%s)%s'%(fmt_time(e['pos']),e.get('source_name',''),left),
           'showtitle':e.get('showtitle') or '','season':e.get('season',-1) if e.get('season') is not None else -1,'episode':e.get('episode',-1) if e.get('episode') is not None else -1,'tmdb':{'fanart':e.get('fanart','')}}
        item('%s – %s-tól [%s]'%(e.get('title',''),fmt_time(e['pos']),e.get('source_name','')),url('resume_play',gid=gid),False,row=r,
             context=[('Megjelölés megnézettként','RunPlugin('+url('mark',gid=gid,w='1')+')'),('Keresés erre a címre','Container.Update('+url('search',term=re.sub(r'\s*\(\d{4}\)$','',e.get('title','')))+')')])
    local=local_rows('both',resume=True)
    if local: rows.extend(local)
    for r in local:
        item(display_label(r)+' [Saját médiatár]',r['path'],False,row=r)
    if not watch.in_progress(PROFILE) and not local and not WIDGET:
        action_item('[COLOR grey]Nincs félbehagyott tartalom. A gyűjtőből indított lejátszásokat a bővítmény automatikusan követi.[/COLOR]','noop')
    finish(content='movies')

def resume_play(gid):
    e=watch.load_state(PROFILE).get(gid)
    if not e or not e.get('path'): notice('Ez a tétel már nem érhető el.'); finish(False); return
    r=dict(e); r['tmdb']=None; finish(False)
    info=dict(e); info['gid']=gid; info['resume']=int(e.get('pos',0)); info['t']=time.time()
    info.setdefault('row',{'title':e.get('title',''),'kind':e.get('kind') or 'movie','thumb':e.get('thumb',''),'tmdb':{'fanart':e.get('fanart','')}})
    WIN.setProperty(NOWPLAYING,json.dumps(info,ensure_ascii=False))
    if e.get('source')=='local' and e.get('path','').startswith(core.PLUGIN):
        xbmc.executebuiltin('RunPlugin(%s)'%e['path'].replace('resume=0','resume=1'))
    else:
        xbmc.executebuiltin('PlayMedia(%s)'%e['path'])

def watchlist_menu():
    new=watch.new_episodes(PROFILE)
    for i,r in enumerate(new):
        when=time.strftime('%m.%d. %H:%M',time.localtime(r.get('found',0)))
        path=r['path'] if r.get('folder') else url('play_new',i=str(i))
        item('[B]ÚJ[/B] %s [%s, %s]'%(display_label(r),r.get('source_name',''),when),path,bool(r.get('folder')),row=r)
    if new: action_item('Új epizódok listájának ürítése','clear_new')
    action_item('Ellenőrzés most','check_now')
    wl=watch.watchlist(PROFILE)
    for key,e in sorted(wl.items(),key=lambda kv:normalized(kv[1].get('title',''))):
        item('Figyelt: '+e.get('title',key),url('search',term=e.get('title',key)),True,
             context=[('Figyelés befejezése','RunPlugin('+url('unfollow',key=key)+')')])
    if not wl and not WIDGET:
        action_item('[COLOR grey]Még nincs figyelt sorozat. Egy sorozat helyi menüjében (hosszú OK / C gomb) válaszd a „Sorozat figyelése” pontot.[/COLOR]','noop')
    finish(content='episodes')

def check_now():
    if not watch.watchlist(PROFILE): notice('Még nincs figyelt sorozat.'); finish(False); return
    rows,_,_,_=cached_collect('shows',progress_heading='Figyelt sorozatok ellenőrzése...',force=True)
    fresh=watch.check_new(PROFILE,rows)
    finish(False)
    D.notification(TITLE,'%d új epizód'%len(fresh) if fresh else 'Nincs új epizód a figyelt sorozatokból')
    xbmc.executebuiltin('Container.Refresh')

def favorites():
    for t in read_json(PROFILE,'favorite_titles.json',[]):
        if isinstance(t,str): item(t,url('search',term=t),context=[('Törlés a kedvencekből','RunPlugin('+url('fav_remove',title=t)+')')])
    finish(content='files')

def search_history():
    action_item('Új keresés','search_ask')
    for term in history_terms(PROFILE):
        item(term,url('search',term=term),context=[('Keresés törlése az előzményekből','RunPlugin('+url('history_remove',term=term)+')')])
    if history_terms(PROFILE): action_item('Összes keresési előzmény törlése','history_clear')
    finish(content='files')

def save_search(term):
    try: remember_term(PROFILE,term)
    except OSError: xbmc.log(ID+': A keresési előzmények nem menthetők.',xbmc.LOGERROR)

# ---- settings, backup ------------------------------------------------------

BACKUP_FILES=('catalog_routes_v4.json','auto_routes.json','source_flags.json','manual_sources.json','favorite_titles.json','search_history.json',
              'watch_state.json','watchlist.json','watchlist_seen.json','new_episodes.json','settings.xml')

def open_settings():
    before=tmdb_settings()[1]
    xbmcaddon.Addon(ID).openSettings()
    on,key,lang,_=tmdb_settings()
    if key and key!=before:
        try:
            tmdb.Client(key,lang).check(); D.notification(TITLE,'TMDb-kulcs rendben')
        except Exception as e:
            D.ok(TITLE,'A TMDb-kulcs nem működik (%s). Ellenőrizd, hogy a v3 API-kulcsot vagy az olvasási tokent másoltad-e be.'%type(e).__name__)
    drop_all_results()

def drop_all_results():
    core.drop_all()

BACKUP_NAME='magyarstream_mentes_%s.zip'

def build_backup():
    """The backup as bytes, built in memory (no temporary file)."""
    import io
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        for f in BACKUP_FILES:
            if f=='settings.xml': continue
            p=os.path.join(PROFILE,f)
            if os.path.exists(p): z.write(p,f)
        # settings from Kodi itself, not from the file Kodi may still rewrite
        names=('tmdb_enabled','tmdb_key','tmdb_lang','tmdb_limit','pages_search','pages_list','pages_genre','pages_year',
               'cache_hours','parallel','bg_enabled','bg_hours','notify','track')
        values={k:core.setting(k,'') for k in names}
        try:
            with open(os.path.join(PROFILE,'settings.xml'),'rb') as f: on_disk=settings_from_xml(f.read())
        except OSError: on_disk={}
        for k in names:
            if not values.get(k) and on_disk.get(k): values[k]=on_disk[k]
        z.writestr('settings.json',json.dumps(values,ensure_ascii=False))
    return buf.getvalue(),values.get('tmdb_key','')

def kodi_app_dirs():
    """Folders Android always lets Kodi write: its own app folder on each storage."""
    home=xbmcvfs.translatePath('special://home/')
    m=re.search(r'(/Android/data/[^/]+/files)',home.replace('\\','/'))
    return m.group(1) if m else None

def write_file(path,data):
    folder=path.rsplit('/',1)[0]
    if folder and not xbmcvfs.exists(folder+'/'): xbmcvfs.mkdirs(folder)
    f=xbmcvfs.File(path,'w')
    try: ok=f.write(bytearray(data))
    finally: f.close()
    if not ok or not xbmcvfs.exists(path): raise IOError('nem írható')
    try:
        if xbmcvfs.Stat(path).st_size()!=len(data): raise IOError('hiányos fájl')
    except AttributeError: pass

def save_to_user_folder(data,name,heading):
    """Write a file where the user chose; on Android fall back to Kodi's own folders.
    Returns (path, where, errors) or (None, None, errors)."""
    folder=D.browse(3,heading,'files')
    if not folder: return None,None,None
    folder=folder.replace('\\','/').rstrip('/')
    tries=[(folder+'/'+name,'a kiválasztott mappába')]
    app=kodi_app_dirs()
    sm=re.match(r'^(/storage/[^/]+|/mnt/media_rw/[^/]+|/mnt/usb/[^/]+)',folder)
    if app and sm and app not in folder:
        # Android: removable drives are writable only in the app's own folder there
        tries.append((sm.group(1)+app+'/MagyarStream/'+name,'ugyanerre a meghajtóra, a Kodi saját mappájába'))
    tries.append((xbmcvfs.translatePath('special://profile/addon_data/%s/mentesek/'%ID)+name,'a Kodi saját adatmappájába (tartalék)'))
    errors=[]
    for path,where in tries:
        try: write_file(path,data)
        except Exception as e:
            errors.append('%s: %s'%(path,e)); xbmc.log('%s: írás sikertelen ide: %s (%s)'%(ID,path,e),xbmc.LOGWARNING); continue
        return path,where,errors
    return None,None,errors

ANDROID_NOTE=('\n\nA kiválasztott helyre az Android nem engedte az írást. Ez a pendrive-oknál gyakori: ott a Kodi csak a saját mappájába írhat '
              '(Android/data/.../files/MagyarStream). Számítógépen a pendrive-ot megnyitva ebben a mappában találod.')

def backup():
    try: data,key=build_backup()
    except Exception as e:
        D.ok(TITLE,'A mentés összeállítása nem sikerült: %s'%e); return
    path,where,errors=save_to_user_folder(data,BACKUP_NAME%time.strftime('%Y%m%d_%H%M'),'Hová mentsem? (pendrive, belső tár vagy hálózati mappa)')
    if errors is None: return
    if not path:
        D.textviewer(TITLE+' – a mentés nem sikerült','Egyik helyre sem sikerült írni:\n\n'+'\n'.join(errors)); return
    msg='Mentve %s:\n%s'%(where,path)
    msg+='\n\nTMDb-kulcs: '+('mentve (…%s)'%key[-4:] if key else '[B]NINCS a mentésben.[/B] Ha most írtad be, zárd be a Beállítások ablakot OK-val, majd mentsd újra a Szolgáltatások → Mentés fájlba ponttal.')
    if errors: msg+=ANDROID_NOTE+' A Visszaállításnál is ezt a mappát keresd meg.'
    write_json(PROFILE,'last_backup.json',{'path':path})
    D.textviewer(TITLE+' – mentés',msg)

def build_report():
    """Everything needed to find a bug, without keys, passwords or provider addresses."""
    lines=['MAGYAR STREAM HIBAJELENTÉS – %s'%time.strftime('%Y-%m-%d %H:%M'),'']
    try: ver=xbmcaddon.Addon(ID).getAddonInfo('version')
    except Exception: ver='?'
    lines.append('Bővítmény: %s | Kodi: %s | Python: %s | Rendszer: %s'%(ver,xbmc.getInfoLabel('System.BuildVersion'),sys.version.split()[0],xbmc.getInfoLabel('System.OSVersionInfo') or sys.platform))
    names=('tmdb_enabled','tmdb_lang','tmdb_limit','search_order','pages_search_first','pages_search','pages_list','pages_genre','pages_year',
           'cache_hours','parallel','timeout','bg_enabled','bg_hours','notify','track','audio_pref')
    lines.append('Beállítások: '+', '.join('%s=%s'%(k,core.setting(k,'')) for k in names)+' | TMDb-kulcs: '+('megadva' if core.setting('tmdb_key','') else 'nincs'))
    bg=WIN.getProperty(core.BG); busy=WIN.getProperty(core.BUSY)
    lines.append('Állapot: háttérfrissítés %s, keresés %s'%('fut %d mp óta'%(time.time()-float(bg)) if bg else 'nem fut','fut %d mp óta'%(time.time()-float(busy)) if busy else 'nem fut'))
    lines.append('')
    cfg=routes(PROFILE); auto=discovery.auto_kinds(PROFILE)
    lines.append('FORRÁSOK')
    try:
        for r in sources():
            c=cfg.get(r['addonid'],{})
            kinds=', '.join(sorted(k+('*' if k in auto.get(r['addonid'],()) else '') for k in c if c[k])) or '–'
            lines.append('  %s %s (%s): %s'%(r['addonid'],r.get('version',''),name(r),kinds))
    except Exception as e: lines.append('  (forráslista hiba: %s)'%e)
    lines.append('  (* = automatikusan felismert)')
    lines.append('')
    logdir=xbmcvfs.translatePath('special://logpath/')
    log=os.path.join(logdir,'kodi.log')
    lines.append('NAPLÓ (%s) – a bővítmény sorai és a hozzájuk tartozó hibák'%log)
    try:
        with open(log,encoding='utf-8',errors='replace') as f: raw=f.read().splitlines()[-20000:]
        keep=set()
        for i,l in enumerate(raw):
            if 'magyarstream' in l:
                keep.add(i)
                if 'ERROR' in l or 'Traceback' in l or 'Error' in l:
                    keep.update(range(i,min(len(raw),i+25)))      # the traceback that follows
        out=[raw[i] for i in sorted(keep)][-600:]
        # provider addresses of other add-ons are not needed for the report
        out=[re.sub(r'(plugin://(?!plugin\.video\.magyarstream)[^/\s]+/)\S*',r'\1…',re.sub(r'https?://\S+','<url>',l)) for l in out]
        lines.extend(out or ['(nincs ilyen sor a naplóban)'])
    except OSError as e:
        lines.append('(a napló nem olvasható: %s)'%e)
    return '\n'.join(lines)

def bug_report():
    text=build_report()
    path,where,errors=save_to_user_folder(text.encode('utf-8'),'magyarstream_hibajelentes_%s.txt'%time.strftime('%Y%m%d_%H%M'),
                                          'Hová mentsem a hibajelentést? (pendrive vagy hálózati mappa)')
    if errors is None: return
    if not path:
        D.textviewer(TITLE+' – a hibajelentés nem menthető','Egyik helyre sem sikerült írni:\n\n'+'\n'.join(errors)+'\n\nA jelentés tartalma:\n\n'+text[:6000]); return
    D.textviewer(TITLE+' – hibajelentés','Mentve %s:\n%s\n\nEzt a fájlt küldd el. Nem tartalmaz TMDb-kulcsot, jelszót és a források webcímeit.'%(where,path)+(ANDROID_NOTE if errors else ''))

def apply_settings(values):
    a=xbmcaddon.Addon(ID); n=0
    for k,v in values.items():
        if re.fullmatch(r'[a-z_]+',k) and isinstance(v,str):
            try: a.setSetting(k,v); n+=1
            except Exception: pass
    return n

def settings_from_xml(raw):
    """Old backups: settings.xml in either Kodi format."""
    out={}
    for m in re.finditer(r'<setting\s+id="([^"]+)"(?:\s+value="([^"]*)")?[^>]*?(?:/>|>([^<]*)</setting>)',raw.decode('utf-8','replace')):
        k,v1,v2=m.group(1),m.group(2),m.group(3)
        out[k]=v1 if v1 is not None else (v2 or '')
    return out

def restore():
    last=read_json(PROFILE,'last_backup.json',{}).get('path','')
    src=D.browse(1,'Mentésfájl kiválasztása (magyarstream_mentes_....zip)','files','.zip',False,False,last.rsplit('/',1)[0]+'/' if last else '')
    if not src: return
    if not D.yesno(TITLE,'A visszaállítás felülírja a jelenlegi betanításokat, kedvenceket és figyelt sorozatokat. Folytatod?'): return
    import io
    try:
        f=xbmcvfs.File(src)
        try: data=bytes(f.readBytes())
        finally: f.close()
        if not data: raise IOError('üres vagy nem olvasható')
        z=zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        D.ok(TITLE,'Ez nem a Magyar Stream mentésfájlja.'); return
    except Exception as e:
        D.ok(TITLE,'A fájl nem olvasható (%s).'%e); return
    n=0; ns=0
    os.makedirs(PROFILE,exist_ok=True)
    with z:
        for f in z.namelist():
            if f=='settings.json':
                try: ns=apply_settings(json.loads(z.read(f).decode('utf-8')))
                except ValueError: pass
            elif f=='settings.xml':
                ns=apply_settings(settings_from_xml(z.read(f)))
            elif f in BACKUP_FILES:      # only known files, no paths
                with open(os.path.join(PROFILE,f),'wb') as dst: dst.write(z.read(f))
                n+=1
    drop_all_results()
    D.ok(TITLE,'Visszaállítva: %d adatfájl és %d beállítás (TMDb-kulcs, listák, háttérfrissítés).'%(n,ns))

def diagnostics():
    cfg=routes(PROFILE); rows=[]
    auto={r['addonid'] for r in plugin_rows()}
    on,key,lang,lim=tmdb_settings()
    rows.append('TMDb: '+('bekapcsolva, %s, listánként legfeljebb %d cím'%(lang,lim) if on else ('nincs kulcs megadva' if not key else 'kikapcsolva')))
    rows.append('Háttérfrissítés: '+('%s óránként'%core.setting('bg_hours','6') if setting_bool('bg_enabled',True) else 'kikapcsolva')+' | Párhuzamos lekérés: '+('be' if setting_bool('parallel',True) else 'ki'))
    rows.append('Figyelt sorozatok: %d | Követett lejátszások: %d'%(len(watch.watchlist(PROFILE)),len(watch.load_state(PROFILE))))
    rows.append('')
    for r in sources():
        c=cfg.get(r['addonid'],{}); mode=('betanított kereső'+(' + külön sorozatkereső' if c.get('search_shows') else '') if c.get('search') else ('betanított sorozatkereső' if c.get('search_shows') else None)) or ( ('részleges keresés a listákban' if c.get('movies') or c.get('shows') else 'nincs keresés beállítva'))
        extra=[LABELS[k] for k in ('movies','shows','year') if c.get(k)]+['%d műfaj'%sum(1 for k in c if genre_kind(k) and c[k])]
        rows.append(name(r)+' ('+r['addonid']+') | '+('automatikus' if r['addonid'] in auto else 'kézi')+' | '+mode+' | '+', '.join(extra))
    D.textviewer('Szolgáltatások','\n'.join(rows))

# ---- router -----------------------------------------------------------------

def main():
    global WIDGET
    p={k:v[0] for k,v in parse_qs(sys.argv[2].lstrip('?')).items()}; a=p.get('action','root'); aid=p.get('aid',''); kind=p.get('kind','')
    WIDGET=p.get('widget')=='1'
    try:
        if a=='root': root()
        elif a=='setup': setup()
        elif a=='setup_source': setup_source(aid)
        elif a=='setup_genres': setup_genres(aid)
        elif a=='flag' and p.get('f') in ('search','lists'): finish(False); flag_toggle(aid,p['f'])
        elif a=='flag_lang': finish(False); flag_lang(aid)
        elif a=='manual_sources': manual_sources()
        elif a=='tmdb_menu' and p.get('m') in ('movie','tv'): tmdb_menu(p['m'])
        elif a=='tmdb_years' and p.get('m') in ('movie','tv'): tmdb_years(p['m'])
        elif a=='tmdb_genres' and p.get('m') in ('movie','tv'): tmdb_genres(p['m'])
        elif a=='tmdb_codes' and p.get('m') in ('movie','tv') and p.get('what') in ('lang','country'): tmdb_codes(p['m'],p['what'])
        elif a=='tmdb_list' and p.get('m') in ('movie','tv') and p.get('what') in ('popular','top_rated','trending','now_playing','upcoming','on_the_air','year','genre','similar','lang','country') \
                and (p.get('what')!='lang' or re.fullmatch(r'[a-z]{2}',p.get('genre',''))) and (p.get('what')!='country' or re.fullmatch(r'[A-Z]{2}',p.get('genre',''))):
            yr=p.get('year',''); pg=p.get('page','1')
            tmdb_list(p['m'],p['what'],int(pg) if pg.isdigit() else 1,int(yr) if yr.isdigit() else 0,p.get('genre') or None)
        elif a=='tmdb_title' and p.get('m') in ('movie','tv') and p.get('id','').isdigit(): tmdb_title(p['m'],p['id'])
        elif a=='discover_all': finish(False); run_discovery(sources()); xbmc.executebuiltin('Container.Refresh')
        elif a=='discover':
            finish(False); run_discovery([r for r in sources() if r['addonid']==aid]); xbmc.executebuiltin('Container.Refresh')
        elif a=='test_search':
            term=(p.get('term') or '').strip()
            if term: show_cached('search',term,only=aid)
            else:
                term=D.input('Keresőszó a szolgáltatás teszteléséhez').strip(); finish(False)
                if term: xbmc.executebuiltin('Container.Update(%s)'%url('test_search',aid=aid,term=term))
        elif a=='train': train(aid,kind)
        elif a=='confirm': confirm()
        elif a=='cancel': cancel(); finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='clear': clear_training(aid,kind)
        elif a=='clear_all': clear_training(aid)
        elif a=='all': source_list(sources())
        elif a=='filmio':
            rr=[r for r in sources() if 'filmio' in normalized(name(r)) or 'filmio' in normalized(r['addonid'])]
            source_list(rr) if rr else (notice('Nincs telepített Filmio Kodi-kiegészítő. A hivatalos Filmio alkalmazást külön használd, ha támogatott az eszközödön.'),finish(False))
        elif a=='catalog' and kind in ('movies','shows','both'): show_cached(kind)
        elif a=='search_ask':
            # gombként fut (nem mappaként), így a Kodi nem nyeli el az átugrást a találati listára
            term=D.input('Film- vagy sorozatcím').strip(); finish(False)
            if term:
                save_search(term)          # rögtön az előzmények közé, akkor is, ha valami később elakadna
                xbmc.log(ID+': keresés indul: '+term,xbmc.LOGINFO)
                xbmc.executebuiltin('Container.Update(%s)'%url('search',term=term))
        elif a=='search':
            term=(p.get('term') or '').strip()
            if term:
                if not show_cached('search_deep' if p.get('deep')=='1' else 'search',term) and p.get('deep')!='1': save_search(term)
            else:
                term=D.input('Film- vagy sorozatcím').strip(); finish(False)
                if term: xbmc.executebuiltin('Container.Update(%s)'%url('search',term=term))
        elif a=='refresh':
            drop_results(p.get('key','')); finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='history': search_history()
        elif a=='genres' and kind in ('movies','shows'):
            for g in GENRES: entry(g,'genre_list',kind=kind,genre=g)
            finish(content='files')
        elif a=='genre_list' and kind in ('movies','shows') and p.get('genre') in GENRES:
            m_='movie' if kind=='movies' else 'tv'
            if tmdb_settings()[0] and p['genre'] in tmdb.GENRE_IDS[m_] and not WIDGET:
                entry('[COLOR yellow][TMDb][/COLOR] Az összes %s %s – népszerűség szerint'%(p['genre'].lower(),'film' if kind=='movies' else 'sorozat'),'tmdb_list',m=m_,what='genre',genre=p['genre'])
            show_cached('genre_'+kind,p['genre'])
        elif a=='years' and kind in ('movies','shows'):
            now=time.localtime().tm_year
            for y in range(now,1999,-1): entry(str(y),'year_list',kind=kind,span=str(y))
            for d in range(1990,1919,-10): entry('%d–%d'%(d,d+9),'year_list',kind=kind,span='%d-%d'%(d,d+9))
            entry('1920 előtt','year_list',kind=kind,span='1890-1919')
            finish(content='files')
        elif a=='year_list' and kind in ('movies','shows') and re.fullmatch(r'\d{4}(-\d{4})?',p.get('span','')):
            if tmdb_settings()[0] and '-' not in p['span'] and not WIDGET:
                entry('[COLOR yellow][TMDb][/COLOR] A(z) %s. év összes %s – népszerűség szerint'%(p['span'],'filmje' if kind=='movies' else 'sorozata'),'tmdb_list',m='movie' if kind=='movies' else 'tv',what='year',year=p['span'])
            show_cached('year_'+kind,p['span'])
        elif a=='history_remove':
            remove_term(PROFILE,p.get('term','')); finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='history_clear':
            if D.yesno(TITLE,'Törlöd az összes keresési előzményt?'):
                write_json(PROFILE,HISTORY_FILE,[]); finish(False); xbmc.executebuiltin('Container.Refresh')
            else: finish(False)
        elif a=='resume': resume_menu()
        elif a=='resume_play': resume_play(p.get('gid',''))
        elif a=='detail': detail(p.get('key',''),p.get('more')=='1',p.get('q',''))
        elif a=='facets': facets(p.get('key',''))
        elif a=='recommended': recommended_view()
        elif a=='tmdb_watchlist': tmdb_watchlist_view()
        elif a=='tmdb_link': finish(False); tmdb_link()
        elif a=='tmdb_unlink': finish(False); tmdb_unlink()
        elif a=='wl_set' and p.get('m') in ('movie','tv') and p.get('id','').isdigit():
            finish(False); c=tmdb_client(); ac=account()
            if c and ac:
                try:
                    tmdb.set_watchlist(c,int(ac['id']),ac['session'],p['m'],p['id'],p.get('on')=='1')
                    D.notification(TITLE,'Hozzáadva a megnézendő listához' if p.get('on')=='1' else 'Eltávolítva a megnézendő listából')
                    if p.get('on')!='1': xbmc.executebuiltin('Container.Refresh')
                except Exception as e: notice('Nem sikerült (%s).'%type(e).__name__)
        elif a=='seasons' and p.get('id','').isdigit(): seasons_view(p['id'])
        elif a=='season' and p.get('id','').isdigit() and p.get('s','').isdigit(): season_view(p['id'],int(p['s']))
        elif a=='episode' and p.get('id','').isdigit() and p.get('s','').isdigit() and p.get('e','').isdigit(): episode_view(p['id'],int(p['s']),int(p['e']))
        elif a=='episode_play' and p.get('id','').isdigit() and p.get('s','').isdigit() and p.get('e','').isdigit():
            finish(False); episode_play(p['id'],int(p['s']),int(p['e']),p.get('next')=='1')
        elif a=='cast' and p.get('m') in ('movie','tv') and p.get('id','').isdigit(): cast_menu(p['m'],p['id'])
        elif a=='person' and p.get('pid','').isdigit(): person_view(p['pid'])
        elif a=='people_search': people_search()
        elif a=='people' and p.get('q','').strip(): people_view(p['q'].strip()[:100])
        elif a=='facet' and re.fullmatch(r'(lang:[a-z]{2}|country:[A-Z]{2})',p.get('f','')): facet(p.get('key',''),p['f'])
        elif a=='play': play(p.get('key',''),p.get('i','0'),p.get('resume')=='1')
        elif a=='play_best':
            g=load_group(p.get('key','')); finish(False)
            if g: play_best(g,p.get('resume')=='1')
            else: notice('A lista lejárt. Térj vissza, és frissítsd a listát.')
        elif a=='play_new':
            new=watch.new_episodes(PROFILE)
            try: r=new[int(p.get('i','-1'))]
            except (ValueError,IndexError): finish(False); return
            finish(False); start_playback(r)
        elif a=='local_play' and kind in ('movie','episode'):
            finish(False); rpc('Player.Open',{'item':{kind+'id':int(p['id'])},'options':{'resume':p.get('resume')=='1'}})
        elif a=='favorites': favorites()
        elif a in ('fav_add','fav_remove'):
            t=p.get('title','').strip()[:250]; f=[x for x in read_json(PROFILE,'favorite_titles.json',[]) if isinstance(x,str) and x!=t]
            if a=='fav_add' and t: f.append(t)
            write_json(PROFILE,'favorite_titles.json',f[-300:]); finish(False); D.notification(TITLE,'Kedvencek frissítve')
            if a=='fav_remove': xbmc.executebuiltin('Container.Refresh')
        elif a=='watchlist': watchlist_menu()
        elif a=='follow':
            t=p.get('title','').strip(); tid=p.get('tmdb','')
            finish(False)
            if t and watch.follow(PROFILE,t,int(tid) if tid.isdigit() else None):
                D.notification(TITLE,'Figyelve: '+t)
        elif a=='unfollow':
            watch.unfollow(PROFILE,p.get('key','')); finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='clear_new':
            watch.clear_new(PROFILE); finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='check_now': check_now()
        elif a=='mark':
            gid=p.get('gid','')
            if gid: watch.set_watched(PROFILE,gid,p.get('w')=='1',{'title':p.get('title','')})
            finish(False); xbmc.executebuiltin('Container.Refresh')
        elif a=='settings': finish(False); open_settings()
        elif a=='backup': finish(False); backup()
        elif a=='restore': finish(False); restore()
        elif a=='diagnostics': finish(False); diagnostics()
        elif a=='bug_report': finish(False); bug_report()
        elif a=='report': D.textviewer(TITLE,p.get('text','')); finish(False)
        else: finish(False)
    except Exception as e:
        xbmc.log('%s: %s: %s'%(ID,type(e).__name__,e),xbmc.LOGERROR)
        if not WIDGET: notice('A művelet nem sikerült: '+type(e).__name__)
        finish(False)
if __name__ == '__main__':
    # Automatikus VPN-váltás: magyar tartalom – a VPN kikapcsol (VPN-váltó); a beállításokban kikapcsolható
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if vpnvalto is None or vpnvalto.kiegeszito_indul('HU'):
        main()
