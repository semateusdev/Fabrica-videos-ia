"""Bounded real web discovery and extraction, with local cache and robots checks."""
import hashlib
import ipaddress
import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET
import requests

USER_AGENT='ColombiaHistoricalResearch/1.0 (educational research; contact: local user)'
HEADERS={'User-Agent':USER_AGENT}
PREFERRED=('gov.co','edu.co','banrepcultural.org','bibliotecanacional.gov.co','icanh.gov.co')
SECONDARY=('eltiempo.com','elespectador.com','senalmemoria.co')
ACADEMIC_TYPES={'article','book','book-chapter','dissertation','preprint','report'}
MAX_BYTES=2_000_000
REQUEST_ATTEMPTS=3

class ParagraphExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.depth=0; self.hidden=0; self.title_depth=0; self.text=[]; self.title=[]; self.publication_date=None
    def handle_starttag(self,tag,attrs):
        if tag=='meta':
            meta=dict(attrs)
            if (meta.get('property') or meta.get('name') or '').casefold() in ('article:published_time','datepublished','dc.date.issued'):
                self.publication_date=meta.get('content') or self.publication_date
        if tag in ('script','style','nav','footer','header','aside'): self.hidden+=1
        if tag=='p' and not self.hidden: self.depth+=1
        if tag=='title': self.title_depth+=1
    def handle_endtag(self,tag):
        if tag=='p' and self.depth: self.depth-=1
        if tag=='title' and self.title_depth: self.title_depth-=1
        if tag in ('script','style','nav','footer','header','aside') and self.hidden: self.hidden-=1
    def handle_data(self,data):
        if self.depth and not self.hidden: self.text.append(data+' ')
        if self.title_depth: self.title.append(data+' ')


def _cache_key(value): return hashlib.sha256(value.encode('utf-8')).hexdigest()
def _valid_url(url):
    u=urlparse(url)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password: return False
    try:
        ip=ipaddress.ip_address(u.hostname)
        return ip.is_global
    except ValueError:
        return '.' in u.hostname and not u.hostname.casefold().endswith(('.local','.localhost'))


def _get(session, url, *, params=None, timeout=20, redirect_guard=None):
    retry_status={408,425,429,500,502,503,504}
    for attempt in range(REQUEST_ATTEMPTS):
        try:
            response=session.get(url,params=params,headers=HEADERS,timeout=timeout,allow_redirects=False)
            for _ in range(4):
                if response.status_code not in (301,302,303,307,308): break
                url=urljoin(response.url,response.headers.get('Location',''))
                if not _valid_url(url): raise ValueError('Invalid redirect destination')
                if redirect_guard is not None and not redirect_guard(url): raise PermissionError('Redirect destination disallows retrieval')
                response=session.get(url,headers=HEADERS,timeout=timeout,allow_redirects=False)
            if response.status_code in (301,302,303,307,308): raise ValueError('Too many redirects')
            if response.status_code in retry_status and attempt+1<REQUEST_ATTEMPTS:
                time.sleep(0.25*(attempt+1)); continue
            response.raise_for_status()
            break
        except (requests.Timeout,requests.ConnectionError):
            if attempt+1>=REQUEST_ATTEMPTS: raise
            time.sleep(0.25*(attempt+1))
    if len(response.content)>MAX_BYTES: raise ValueError('Document exceeds size limit')
    return response


def _words(text):
    plain=''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if not unicodedata.combining(c))
    return {word for word in re.findall(r'[a-z0-9]+',plain) if len(word)>=4 and word not in {'historia','historico','colombia','colombiano','colombianos','colombianas','archivo','fuentes','colombiana','durante','como','cuales','donde','cuando','para','sobre','entre','anos','veia','antiguamente','tradicionalmente','celebrabamos','celebramos','celebraban'}}


def _institutional_priority(url):
    host=(urlparse(url).hostname or '').lower()
    return 0 if any(host==suffix or host.endswith('.'+suffix) for suffix in PREFERRED) else 1


def topic_years(topic):
    years={int(year) for year in re.findall(r'\b(?:1[5-9]|20)\d{2}\b',topic)}
    if not years:
        decades=re.findall(r'\b(?:años|anos|década de|decada de)\s+(?:los\s+)?([2-9]0)\b',topic,re.I)
        for decade in decades:
            start=1900+int(decade)
            years.update((start,start+9))
    return years


def source_category(item):
    host=(urlparse(item.get('url','')).hostname or '').lower()
    if any(host==suffix or host.endswith('.'+suffix) for suffix in ('gov.co','banrepcultural.org')):
        return 'colombian_official'
    if any(host==suffix or host.endswith('.'+suffix) for suffix in ('edu.co','edu','ac.uk')):
        return 'educational_institution'
    if item.get('provider')=='openalex_oa' and item.get('work_type') in ACADEMIC_TYPES:
        return 'academic_openalex'
    if any(host==suffix or host.endswith('.'+suffix) for suffix in ('senalmemoria.co','biblored.gov.co')):
        return 'colombian_cultural'
    if any(host==suffix or host.endswith('.'+suffix) for suffix in ('eltiempo.com','elespectador.com')):
        return 'colombian_journalism'
    return None


def rank_search_results(found, topic):
    topic_words=_words(topic)
    years=topic_years(topic)
    visual_request=bool(re.search(r'\b(como era|cómo era|aspecto|apariencia|calles|arquitectura|centro hist[oó]rico)\b',topic,re.I))
    def temporal_score(title):
        dates=[int(year) for year in re.findall(r'\b(?:1[5-9]|20)\d{2}\b',title)]
        if not years or not dates: return 0
        if any(min(dates)<=year<=max(dates) for year in years): return 1
        return -1 if min(abs(year-date) for year in years for date in dates)>25 else 0
    def visual_score(title):
        words=_words(title)
        return int(bool(words & {'arquitectura','urbana','urbanismo','edificio','edificios','calle','calles','plaza','plazas','pasaje','barrio','centro'})) if visual_request else 0
    return sorted(found,key=lambda item:(-visual_score(item['title']),-temporal_score(item['title']),-len(_words(item['title']) & topic_words),
        _institutional_priority(item['url']),item['url']))


def search_openalex(query, *, session=requests):
    """Discover open-access papers; use their public abstract records as grounded evidence."""
    if not allowed_by_robots('https://api.openalex.org/works',session):
        raise PermissionError('OpenAlex robots.txt disallows search')
    response=_get(session,'https://api.openalex.org/works',params={
        'search':query,'filter':'open_access.is_oa:true','per-page':12,
        'select':'id,display_name,primary_location,open_access,type,publication_date'},timeout=20)
    results=[]
    for work in response.json().get('results',[]):
        title=work.get('display_name') or ''
        location=work.get('primary_location') or {}
        url=location.get('landing_page_url') or (work.get('open_access') or {}).get('oa_url')
        if url and title and work.get('type') in ACADEMIC_TYPES and _valid_url(url) and (_words(title) & _words(query)):
            openalex_id=work.get('id')
            if isinstance(openalex_id,str) and openalex_id.startswith('https://openalex.org/'):
                retrieval_url='https://api.openalex.org/works/'+openalex_id.rsplit('/',1)[-1]
            else: retrieval_url=None
            results.append({'url':url,'title':title,'query':query,'provider':'openalex_oa',
                            'retrieval_url':retrieval_url,'work_type':work['type']})
    return results


def _openalex_abstract(work):
    index=work.get('abstract_inverted_index')
    if not isinstance(index,dict) or not index: return ''
    tokens={}
    for token,positions in index.items():
        if isinstance(positions,list):
            for position in positions:
                if isinstance(position,int) and position>=0: tokens[position]=token
    return ' '.join(tokens[position] for position in sorted(tokens))


def search_web(queries, *, limit=12, session=requests, cache_dir=None, topic=None):
    """Search Wikipedia's public search API and Bing RSS; never synthesize results."""
    cache_path = Path(cache_dir)/('search_'+_cache_key(json.dumps({'version':9,'queries':queries,'limit':limit,'topic':topic},ensure_ascii=False))+'.json') if cache_dir else None
    if cache_path and cache_path.is_file():
        saved=json.loads(cache_path.read_text(encoding='utf-8')); return saved['results'],saved['errors']
    found=[]; seen=set(); failures=[]
    def add(url,title,query,provider,retrieval_url=None,work_type=None):
        if url.startswith('http://'): url='https://'+url[7:]
        if _valid_url(url) and url not in seen and (_words(title) & _words(query)):
            seen.add(url); found.append({'url':url,'title':title,'query':query,'provider':provider,
                                         'retrieval_url':retrieval_url,'work_type':work_type})
    # Optional local discovery leads; URLs are still retrieved, policy-checked and
    # screened like every other result. Their descriptions are not evidence.
    directory=Path(__file__).resolve().parent/'research_source_leads.json'
    if directory.is_file():
        entries=json.loads(directory.read_text(encoding='utf-8'))
        if not isinstance(entries,list): raise ValueError('Invalid research source leads')
        topic_terms=_words(topic or queries[0])
        for lead in entries:
            if not isinstance(lead,dict) or not isinstance(lead.get('terms'),list) or not all(isinstance(t,str) for t in lead['terms']):
                raise ValueError('Invalid research source lead')
            if topic_terms & _words(' '.join(lead['terms'])):
                add(lead.get('url',''),lead.get('title',''),topic or queries[0],'institutional_directory')
    scholarly_queries=[]
    for query in queries:
        if not re.search(r'\bsite:',query,re.I) and query not in scholarly_queries:
            scholarly_queries.append(query)
        if len(scholarly_queries)>=4: break
    if not scholarly_queries: scholarly_queries=[topic or queries[0]]
    for scholarly_query in scholarly_queries:
        try:
            for item in search_openalex(scholarly_query,session=session):
                add(item['url'],item['title'],item['query'],item['provider'],item.get('retrieval_url'),item.get('work_type'))
        except (requests.RequestException,ValueError,KeyError,TypeError,PermissionError,RuntimeError) as exc:
            failures.append('openalex: '+str(exc)[:160])
    for query in queries:
        try:
            r=_get(session,'https://es.wikipedia.org/w/api.php',params={'action':'query','list':'search','srsearch':query,'srlimit':5,'format':'json','utf8':1})
            hits=r.json().get('query',{}).get('search',[])
            for item in hits:
                title=item.get('title','')
                if title: add('https://es.wikipedia.org/wiki/'+quote(title.replace(' ','_')),title,query,'wikipedia_search')
            # Search-result pages may cite Colombian institutions; discover their real URLs.
            if hits and hits[0].get('title'):
                links=_get(session,'https://es.wikipedia.org/w/api.php',params={'action':'query','prop':'extlinks','titles':hits[0]['title'],'ellimit':50,'format':'json'})
                for page in links.json().get('query',{}).get('pages',{}).values():
                    for link in page.get('extlinks',[]):
                        url=link.get('*',''); host=(urlparse(url).hostname or '').lower()
                        if any(host==suffix or host.endswith('.'+suffix) for suffix in PREFERRED+SECONDARY):
                            add(url,hits[0]['title']+' ? institutional source',query,'wikipedia_external_link')
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc: failures.append('wikipedia: '+str(exc)[:160])
        try:
            r=_get(session,'https://www.bing.com/search',params={'q':query+' historia Colombia','format':'rss'})
            for item in ET.fromstring(r.content).findall('./channel/item'):
                add(item.findtext('link',''),item.findtext('title',''),query,'bing_rss')
        except (requests.RequestException,ValueError,ET.ParseError) as exc: failures.append('bing: '+str(exc)[:160])
    found=rank_search_results([item for item in found if source_category(item)],topic or queries[0])
    if not found: raise RuntimeError('No accessible search results: '+'; '.join(failures))
    found=found[:limit]
    if cache_path:
        cache_path.parent.mkdir(parents=True,exist_ok=True)
        with cache_path.open('x',encoding='utf-8') as f: json.dump({'results':found,'errors':failures},f,ensure_ascii=False,indent=2)
    return found, failures


def allowed_by_robots(url, session=requests):
    u=urlparse(url); robots=f'{u.scheme}://{u.netloc}/robots.txt'
    try:
        r=session.get(robots,headers=HEADERS,timeout=15,allow_redirects=False)
    except requests.RequestException as exc: raise RuntimeError('Cannot check robots policy') from exc
    if r.status_code in (404,410): return True
    if r.status_code!=200 or len(r.content)>500_000: raise RuntimeError('Robots policy unavailable')
    parser=RobotFileParser(); parser.set_url(robots); parser.parse(r.text.splitlines())
    return parser.can_fetch(USER_AGENT,url)


def retrieve_document(item, cache_dir, *, session=requests, include_full_html=False):
    url=item['url']; cache_dir=Path(cache_dir); cache_dir.mkdir(parents=True,exist_ok=True)
    if not _valid_url(url): raise ValueError('Invalid public URL')
    cache=cache_dir/(_cache_key(url)+'.json')
    if cache.exists(): return json.loads(cache.read_text(encoding='utf-8'))
    provider=item.get('provider')
    retrieval_url=item.get('retrieval_url') or url
    if not allowed_by_robots(retrieval_url,session): raise PermissionError('robots.txt disallows retrieval')
    if provider=='openalex_oa':
        response=_get(session,retrieval_url)
        try:
            work=response.json(); text=_openalex_abstract(work)
        except (ValueError,TypeError,AttributeError) as exc: raise ValueError('Invalid OpenAlex record') from exc
        if work.get('type') not in ACADEMIC_TYPES: raise ValueError('OpenAlex record is not an eligible academic work')
        if len(text)<160: raise ValueError('OpenAlex record has no usable open-access abstract')
        final_url=url
        full_text_url=None
        if include_full_html:
            # Public landing pages are optional; respect robots and redirects and retain
            # the verified abstract if the page is unavailable or not useful HTML.
            try:
                if allowed_by_robots(url,session):
                    landing=_get(session,url,timeout=15,redirect_guard=lambda target:allowed_by_robots(target,session))
                    if 'html' in landing.headers.get('Content-Type','').lower():
                        body=ParagraphExtractor(); body.feed(landing.text)
                        candidate=re.sub(r'\s+',' ',' '.join(body.text)).strip()
                        if len(candidate)>=1000 and len(_words(item['title']) & _words(candidate))>=2:
                            text=candidate; full_text_url=landing.url
            except (requests.RequestException,ValueError,PermissionError,RuntimeError,AttributeError):
                pass
    else:
        response=_get(session,url,redirect_guard=lambda target:allowed_by_robots(target,session))
        content_type=response.headers.get('Content-Type','').lower()
        if 'html' not in content_type: raise ValueError('Only accessible HTML documents supported in MVP')
        parser=ParagraphExtractor(); parser.feed(response.text)
        text=re.sub(r'\s+',' ',' '.join(parser.text)).strip()
        if len(text)<400: raise ValueError('Insufficient accessible document text')
        final_url=response.url
    record={'url':final_url,'discovered_url':url,'retrieval_url':retrieval_url if provider=='openalex_oa' else None,
            'provider':provider,'title':item['title'] if provider=='openalex_oa' else (re.sub(r'\s+',' ',' '.join(parser.title)).strip() or item['title']),
            'retrieved_at':datetime.now(timezone.utc).isoformat(),'text':text[:40000],
            'text_sha256':_cache_key(text[:40000]),'search_query':item['query'],'provider':provider,
            'work_type':work.get('type') if provider=='openalex_oa' else None,
            'publication_date':work.get('publication_date') if provider=='openalex_oa' else parser.publication_date,
            'full_text_url':full_text_url if provider=='openalex_oa' else None,
            'content_kind':('public_html' if full_text_url else 'openalex_abstract') if provider=='openalex_oa' else 'public_html'}
    with cache.open('x',encoding='utf-8') as handle: json.dump(record,handle,ensure_ascii=False,indent=2)
    return record


def collect(queries, cache_dir, *, max_results=12, max_sources=5, session=requests, topic=None, strict_period=True, scope_geography='', include_full_html=False):
    results,errors=search_web(queries,limit=max_results,session=session,cache_dir=cache_dir,topic=topic)
    place_terms={word for word in _words(scope_geography) if not word.isdigit()}
    if place_terms:
        # Requested place in a title is a useful relevance signal; it is not proof of entailment.
        results=sorted(results,key=lambda item:-len(_words(item.get('title','')) & place_terms))
    documents=[]
    for item in results:
        if len(documents)>=max_sources: break
        try:
            category=source_category(item)
            if not category:
                errors.append(item['url']+': outside source policy'); continue
            doc=retrieve_document(item,cache_dir,session=session,include_full_html=include_full_html) if include_full_html else retrieve_document(item,cache_dir,session=session)
            if category!='academic_openalex' and doc.get('provider')!='openalex_oa' and source_category({'url':doc['url']})!=category:
                errors.append(item['url']+': redirected outside source policy'); continue
            if category=='academic_openalex' and doc.get('work_type') not in ACADEMIC_TYPES:
                errors.append(item['url']+': academic work type not verified in retrieval'); continue
            terms=_words(topic or queries[0]); matched=terms & _words(doc['title']+' '+doc['text'])
            if len(matched)<min(2,len(terms)):
                errors.append(item['url']+': insufficient topic relevance'); continue
            if place_terms and not (place_terms & _words(doc['title']+' '+doc['text'])):
                errors.append(item['url']+': requested geography not mentioned in accessible text'); continue
            text=doc['title']+' '+doc['text']
            if topic and re.search(r'\bcolombia\b',topic,re.I) and not re.search(r'\bcolombia(?:no|na|nos|nas)?\b',text,re.I):
                errors.append(item['url']+': no Colombia connection in accessible text'); continue
            years=topic_years(topic or '')
            if strict_period and len(years)==2 and max(years)-min(years)==9:
                start,end=min(years),max(years)
                dates=[int(x) for x in re.findall(r'\b(?:1[5-9]|20)\d{2}\b',text)]
                ranges=[(int(a),int(b)) for a,b in re.findall(r'\b((?:1[5-9]|20)\d{2})\s*[-–—]\s*((?:1[5-9]|20)\d{2})\b',text)]
                short=rf'\b(?:años|anos|década de|decada de)\s+(?:los\s+)?{start%100}\b'
                if not (any(start<=x<=end for x in dates) or any(a<=end and b>=start for a,b in ranges) or re.search(short,text,re.I)):
                    errors.append(item['url']+': requested decade not established in accessible text'); continue
            doc=dict(doc,source_category=category)
            if all(doc['text_sha256']!=x['text_sha256'] for x in documents): documents.append(doc)
        except (requests.RequestException,ValueError,PermissionError,RuntimeError,OSError) as exc:
            errors.append(item['url']+': '+str(exc)[:160])
    if not documents: raise RuntimeError('No accessible research documents. '+ '; '.join(errors[:5]))
    return documents,errors
