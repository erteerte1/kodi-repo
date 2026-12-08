# -*- coding: utf-8 -*-
"""Video info for list items and for the item being played (shared by plugin and service)."""
import xbmc
from catalog import strip_tags, row_year


def set_info(li,row,watched=False):
    """Plot, cast, genres etc. for the skin's info panel. Kodi 20+ InfoTagVideo, 19 fallback."""
    m=row.get('tmdb') or {}
    kind=row.get('kind')
    mediatype=kind if kind in ('movie','episode','tvshow','season') else ('tvshow' if m.get('type')=='tv' else 'movie')
    title=row.get('title') if kind=='episode' else (m.get('title') or strip_tags(row.get('title','')))
    plot=row.get('plot') or ''
    if kind!='episode' or not plot: plot=plot if (plot and not m.get('plot')) else (m.get('plot') or plot)
    if m.get('tagline') and m.get('plot') and kind!='episode': plot='[I]%s[/I]\n%s'%(m['tagline'],plot)
    year=row_year(row)
    genres=list(m.get('genres') or row.get('genre') or [])
    cast=m.get('cast') or []
    tag=None
    try:
        tag=li.getVideoInfoTag()
        if not hasattr(tag,'setPlot'): tag=None
    except Exception: tag=None
    if tag:
        tag.setMediaType(mediatype); tag.setTitle(title or ''); tag.setPlot(plot)
        if m.get('original'): tag.setOriginalTitle(m['original'])
        if year: tag.setYear(int(year))
        if genres: tag.setGenres(genres)
        if m.get('director'): tag.setDirectors(m['director'])
        if m.get('rating'): tag.setRating(float(m['rating']),int(m.get('votes') or 0),'tmdb',True)
        if m.get('runtime'): tag.setDuration(int(m['runtime']))
        if row.get('showtitle'): tag.setTvShowTitle(row['showtitle'])
        if row.get('season',-1)>=0: tag.setSeason(int(row['season']))
        if row.get('episode',-1)>=0: tag.setEpisode(int(row['episode']))
        if m.get('id'): tag.setUniqueIDs({'tmdb':str(m['id'])},'tmdb')
        if watched: tag.setPlaycount(1)
        if cast:
            try: tag.setCast([xbmc.Actor(c['name'],c.get('role',''),i,c.get('thumb','')) for i,c in enumerate(cast)])
            except Exception: pass
    else:
        info={'title':title,'plot':plot,'mediatype':mediatype}
        if year: info['year']=year
        if genres: info['genre']=' / '.join(genres)
        if m.get('original'): info['originaltitle']=m['original']
        if m.get('director'): info['director']=' / '.join(m['director'])
        if m.get('rating'): info['rating']=m['rating']; info['votes']=str(m.get('votes',0))
        if m.get('runtime'): info['duration']=m['runtime']
        if row.get('showtitle'): info['tvshowtitle']=row['showtitle']
        if row.get('season',-1)>=0: info['season']=row['season']
        if row.get('episode',-1)>=0: info['episode']=row['episode']
        if watched: info['playcount']=1
        if cast: info['castandrole']=[(c['name'],c.get('role','')) for c in cast]
        li.setInfo('video',info)
        if cast:
            try: li.setCast([{'name':c['name'],'role':c.get('role',''),'thumbnail':c.get('thumb','')} for c in cast])
            except Exception: pass
    art={}
    thumb=row.get('thumb') or ''
    if m.get('poster'): art['poster']=m['poster']; art['thumb']=thumb if kind=='episode' and thumb else m['poster']
    elif thumb: art['thumb']=thumb; art['poster']=thumb
    if m.get('fanart'): art['fanart']=m['fanart']; art['landscape']=m['fanart']
    if art: li.setArt(art)

