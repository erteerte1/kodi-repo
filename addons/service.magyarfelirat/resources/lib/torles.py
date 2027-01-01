# -*- coding: utf-8 -*-
"""„Magyar felirat törlése” a helyi menüben: egy rész vagy film gépi fordítását törli a közös tárból (GitHub) és erről a
boxról (pendrive, belső tárhely). Saját felirathoz nem nyúl. Ehhez megjegyezzük, melyik listaelem melyik felirat volt."""
import json
import os
import re
import time

import xbmc
import xbmcgui
import xbmcvfs

import felirat
import forras
import posta
from naplo import write as log

MAX = 3000
CIM = 'Magyar felirat törlése'


def _file():
    return xbmcvfs.translatePath('special://profile/addon_data/service.magyarfelirat/elemek.json')


def _load():
    try:
        with open(_file(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def remember_item(it, src):
    """Lejátszáskor: a kijelölt listaelemhez kötjük a feliratot, de csak ha biztosan azt játsszuk. Ha a következő
    rész magától indult, a listában még az előző áll, és annak a neve alatt egy másik rész feliratát törölnénk."""
    label = _plain(it.get('label') or it.get('title') or '')
    ep = _int(src.get('episode'))
    listed = _int(it.get('episode')) or felirat.parse_se(label)[1]
    if ep and listed:
        same = ep == listed
    else:
        a, b = felirat.norm(label), felirat.norm(src.get('title') or src.get('series') or '')
        same = bool(a and b) and (a in b or b in a)
    if same:
        remember(it.get('path', ''), src)


def remember(path, src):
    """A listaelem útvonalához eltesszük, milyen néven keressük és mentjük a feliratát."""
    try:
        if not (path or '').startswith('plugin://') or not (src.get('series') or src.get('title')):
            return
        item = {k: src.get(k) for k in ('kind', 'series', 'season', 'episode', 'title')}
        item.update(film=bool(src.get('film')), season=_int(src.get('season')), episode=_int(src.get('episode')))
        d = _load()
        if {k: v for k, v in (d.get(path) or {}).items() if k != 'ts'} == item:
            return
        d[path] = dict(item, ts=int(time.time()))
        if len(d) > MAX:
            for k in sorted(d, key=lambda k: d[k].get('ts', 0))[:len(d) - MAX]:
                del d[k]
        os.makedirs(os.path.dirname(_file()), exist_ok=True)
        tmp = _file() + '.uj'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, _file())
    except Exception as e:
        log('elem megjegyzése: %r' % e)


def _plain(s):
    return re.sub(r'\[/?(?:COLOR|B|I|UPPERCASE|LOWERCASE|CR)[^\]]*\]', '', s or '', flags=re.I).strip()


def describe(paths, show, title, label, season, episode):
    """A kijelölt elem adatai: ha már játszottuk ezen a boxon, a megjegyzettek, különben a lista adatai."""
    d = _load()
    for p in paths:
        if p and p in d:
            return d[p]
    show, title, label = _plain(show), _plain(title), _plain(label)
    if not episode:
        for t in (label, title):
            s, e = felirat.parse_se(t)
            if e:
                season, episode = season or s, e
                break
    return {'kind': forras.source_kind(next((p for p in paths if p), ''), {}), 'series': show or title or label,
            'season': season or None, 'episode': episode or None, 'title': title or label, 'film': not episode}


def local_files(src, roots):
    """(gépi, saját) feliratfájlok ehhez a részhez ezen a boxon."""
    internal = felirat.fallback_root().rstrip('/\\').lower()
    found = []
    if src.get('film'):
        t = src.get('title') or ''
        for r in roots:
            p = felirat.find_film_subtitle([r], [t], [t]) if t else None
            if p:
                found.append(p)
    else:
        season, episode, name = src.get('season'), int(src['episode']), src.get('series') or ''
        series = felirat.all_series_dirs(roots)
        dirs = (felirat.match_series(series, [name], [name]) or series.get(forras.safe_folder(name)) or []) if name else []
        for p in felirat.index_episodes(dirs)[1]:
            parent = felirat.basename(re.sub(r'[^\\/]+$', '', p))
            se = felirat.episode_from_filename(felirat.basename(p), parent)
            if se and se[1] == episode and (se[0] == season or (season in (None, 1) and se[0] in (None, 0, 1))):
                found.append(p)
    found = list(dict.fromkeys(found))
    auto = [p for p in found if forras.is_auto(p) or p.lower().startswith(internal)]
    return auto, [p for p in found if p not in auto]


def cloud_files(client, src):
    """(gépi, saját) útvonalak a közös tárban; pontos név alapján."""
    import megosztas
    tail = ''
    if src.get('film'):
        slug = megosztas.film_slug(src.get('title') or '')
        tail = 'filmek/%s.srt' % slug if len(slug) >= 3 else ''
    else:
        slug = posta._slug(src.get('series'))[:80]
        tail = '%s/s%02de%02d.srt' % (slug, int(src.get('season') or 1), int(src['episode'])) if slug else ''
    auto = [p for p in (posta.shared_path(src), megosztas.DIRS[1] + '/' + tail if tail else '') if p]
    own = [megosztas.DIRS[0] + '/' + tail] if tail else []
    return [p for p in auto if client.read(p) is not None], [p for p in own if client.read(p) is not None]


def name_of(src):
    if src.get('film'):
        return src.get('title') or '?'
    return '%s – S%02dE%02d' % (src.get('series') or '?', int(src.get('season') or 1), int(src['episode']))


def run(src):
    dlg = xbmcgui.Dialog()
    a = felirat.addon()
    roots = felirat.sub_roots(a)
    name = name_of(src)
    client = felirat.posta_client(a, roots, 'share')
    cloud, cloud_own = [], []
    busy = xbmcgui.DialogProgress()
    busy.create(CIM, '%s[CR]Keresem a feliratát…' % name)
    try:
        if client:
            client.timeout = 15
            client.check()
            cloud, cloud_own = cloud_files(client, src)
        local, local_own = local_files(src, roots)
    except Exception as e:
        log('felirat törlése, keresés: %r' % e)
        dlg.ok(CIM, 'Most nem érem el a felhőt, ezért semmit sem töröltem.[CR]%s' % str(e)[:150])
        return False
    finally:
        busy.close()
    own = 'Saját felirat is van hozzá, ahhoz nem nyúlok.' if local_own or cloud_own else ''
    if not cloud and not local:
        dlg.ok(CIM, '%s[CR]Nem találtam hozzá gépi magyar feliratot.[CR]%s' % (
            name, own or 'Ha biztosan van, indítsd el egyszer ezen a boxon, utána már felismerem.'))
        return False
    lines = [name]
    if cloud:
        lines.append('Felhő: %s' % ', '.join(p[len('magyar/'):] for p in cloud))
    elif client:
        lines.append('Felhő: nincs')
    else:
        lines.append('Felhő: ezen a boxon nincs hozzá kulcs')
    lines.append('Ez a box: %s' % (', '.join(felirat.short_path(p) for p in local) or 'nincs'))
    if own:
        lines.append(own)
    if not dlg.yesno(CIM, '[CR]'.join(lines), nolabel='Mégse', yeslabel='Törlés'):
        return False
    # előbb a felhő: ha az nem sikerül, a boxon se változzon semmi, különben a régi jönne vissza
    try:
        for p in cloud:
            client.delete(p, 'Felirat törölve a boxról: %s' % name[:60])
            if client.read(p) is not None:
                raise posta.PostaHiba('a törlés nem sikerült')
    except Exception as e:
        log('felirat törlése, felhő: %r' % e)
        dlg.ok(CIM, 'A felhőből nem sikerült törölni, ezért a boxon is meghagytam.[CR]%s' % str(e)[:150])
        return False
    left = [p for p in local if not xbmcvfs.delete(p)]
    log('felirat törölve: %s | felhő: %s | box: %s | maradt: %s' % (name, cloud, local, left))
    if left:
        dlg.ok(CIM, 'Ezt nem sikerült törölni a boxról:[CR]%s' % '[CR]'.join(felirat.short_path(p) for p in left))
        return False
    dlg.notification('Magyar felirat', 'Törölve. A következő indításkor újrafordítom.', xbmcgui.NOTIFICATION_INFO, 6000)
    return True


def from_list(li):
    """A helyi menüből: a kijelölt listaelem."""
    lab = xbmc.getInfoLabel
    tag = li.getVideoInfoTag()
    season, episode = tag.getSeason(), tag.getEpisode()
    return run(describe([li.getPath(), lab('ListItem.FileNameAndPath')], tag.getTVShowTitle(), tag.getTitle(),
                        li.getLabel(), season if season > 0 else None, episode if episode > 0 else None))
