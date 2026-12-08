# -*- coding: utf-8 -*-
"""Local search routes; no web scraping or authentication handling."""
import json
import os
import re
from urllib.parse import urlsplit, parse_qsl, urlencode, quote, unquote, urlunsplit
from catalog import sensitive_key, VOLATILE

MARK = '{query}'
BUILTIN = {
    'plugin.video.youtube': ['plugin://plugin.video.youtube/search/?q={query}'],
    'plugin.video.themoviedb.helper': ['plugin://plugin.video.themoviedb.helper/?info=search&tmdb_type=movie&query={query}', 'plugin://plugin.video.themoviedb.helper/?info=search&tmdb_type=tv&query={query}'],
}
PENDING = 'magyarstream.search.training'
SERVICE = 'magyarstream.search.service'


def valid_template(addonid, template):
    try:
        u = urlsplit(template)
        return (isinstance(template,str) and len(template) < 4000 and u.scheme == 'plugin'
                and u.netloc == addonid and template.count(MARK) == 1 and not u.fragment
                and not any(sensitive_key(k) for k,v in parse_qsl(u.query)))
    except (ValueError, TypeError, AttributeError):
        return False


def load(profile):
    try:
        with open(os.path.join(profile,'search_profiles.json'),encoding='utf-8') as f:
            raw=json.load(f)
        if not isinstance(raw,dict): return {}
        return {k:[v for v in vs if valid_template(k,v)] for k,vs in raw.items() if isinstance(vs,list)}
    except (OSError,ValueError):
        return {}


def save(profile, data):
    os.makedirs(profile,exist_ok=True)
    path=os.path.join(profile,'search_profiles.json')
    with open(path+'.tmp','w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(path+'.tmp',path)


def templates(profile, addonid):
    return load(profile).get(addonid) or BUILTIN.get(addonid,[])


def render(template, term):
    return template.replace(MARK,quote(term,safe=''))


def learn(path, addonid, term):
    """Only capture a search term occupying an entire query value or path segment."""
    try:
        u=urlsplit(path)
        if u.scheme != 'plugin' or u.netloc != addonid or u.fragment or len(path)>4000: return None
        term=term.casefold()
        params=parse_qsl(u.query,keep_blank_values=True)
        segments=u.path.split('/')
        qhits=[i for i,(k,v) in enumerate(params) if v.casefold()==term]
        phits=[i for i,v in enumerate(segments) if unquote(v).casefold()==term]
        if len(qhits)+len(phits)!=1: return None
        if qhits:
            i=qhits[0]; params[i]=(params[i][0],MARK)
            query=urlencode(params,quote_via=quote).replace('%7Bquery%7D',MARK)
            candidate=urlunsplit((u.scheme,u.netloc,u.path,query,''))
        else:
            segments[phits[0]]=MARK
            candidate=urlunsplit((u.scheme,u.netloc,'/'.join(segments),u.query,''))
        return candidate if valid_template(addonid,candidate) else None
    except (ValueError,TypeError):
        return None


def teaching_status(path, addonid, term):
    """Return a diagnostic category without exposing any provider URL or parameters."""
    try:
        u=urlsplit(path)
        if u.scheme!='plugin' or u.netloc!=addonid:
            return 'outside'
        if not term: return 'missing_term'
        term=term.casefold()
        values=[v for _,v in parse_qsl(u.query,keep_blank_values=True)]
        segments=[unquote(v) for v in u.path.split('/')]
        vals=values+segments
        hits=sum(v.casefold()==term for v in vals)
        if hits>1: return 'multiple'
        if hits==1: return 'exact'
        if any(term in v.casefold() for v in vals): return 'embedded'
        return 'absent'
    except (ValueError,TypeError,AttributeError):
        return 'invalid'


def sample_template(path, addonid, term):
    """Find one visible literal sample in a query value or path segment.

    Never infer a hidden identifier or decode opaque payloads. Two independent
    samples must produce the same template before a caller saves it.
    """
    from catalog import safe_route
    if not term or not safe_route(addonid,path) or MARK in path:
        return None
    u=urlsplit(path)
    params=[(k,v) for k,v in parse_qsl(u.query,keep_blank_values=True) if not VOLATILE.fullmatch(k)]
    segments=u.path.split('/')
    hits=[]
    for i,(_,v) in enumerate(params):
        for m in re.finditer(re.escape(term),v,re.IGNORECASE):
            hits.append(('q',i,m.start(),m.end()))
    for i,part in enumerate(segments):
        for m in re.finditer(re.escape(term),unquote(part),re.IGNORECASE):
            hits.append(('p',i,m.start(),m.end()))
    if len(hits)!=1: return None
    typ,i,start,end=hits[0]
    if typ=='q':
        key,v=params[i]; params[i]=(key,v[:start]+MARK+v[end:])
    else:
        v=unquote(segments[i]); segments[i]=quote(v[:start],safe='')+MARK+quote(v[end:],safe='')
    query=urlencode(sorted(params),quote_via=quote).replace('%7Bquery%7D',MARK)
    candidate=urlunsplit((u.scheme,u.netloc,'/'.join(segments),query,''))
    return candidate if safe_route(addonid,candidate,True) else None
