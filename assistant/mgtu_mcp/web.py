"""Bounded web tools restricted to official MGTU sites.

DNS pinning, redirect checks, no ambient credentials. Every request — including
each redirect hop — must target a host from config/grounding.json
`allowed_hosts`. There is no fallback to third-party search engines.
"""
from datetime import datetime,timezone
import gzip,http.client,ipaddress,json,re,socket,ssl,time,zlib
from urllib.parse import quote,unquote,urljoin,urlsplit,urlunsplit,urlencode
from xml.etree import ElementTree as ET
from .documents import html_document,xml

UA='MGTU-Local-Assistant/1.0 (public information; bounded read-only requests)'
class WebError(RuntimeError):pass

from pathlib import Path
_ROOT=Path(__file__).resolve().parents[1]
DEFAULT_HOSTS=['magtu.ru','www.magtu.ru','career.magtu.ru','lib.magtu.ru','timetable.magtu.ru']

def _load(name):
    import os
    root=Path(os.environ.get('MGTU_ROOT',_ROOT))
    p=root/'config'/name
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}

def allowed_hosts():
    hosts=_load('grounding.json').get('allowed_hosts') or DEFAULT_HOSTS
    return {h.lower().rstrip('.') for h in hosts}

def catalogue():
    return _load('allowed_sources.json').get('links',[])

def official(url):
    host=(urlsplit(url).hostname or '').lower().rstrip('.')
    return host in allowed_hosts()

def require_official(url):
    if not official(url):
        raise WebError('Ассистент читает только официальные сайты МГТУ: '+', '.join(sorted(allowed_hosts()))+'. Сторонние сайты недоступны.')

def safe_target(url):
    if len(url)>2500 or re.search(r'[\x00-\x20\\]',url):raise WebError('Некорректный адрес страницы.')
    p=urlsplit(url)
    if p.scheme not in ['https','http'] or p.username or p.password or not p.hostname:raise WebError('Разрешены только публичные HTTP/HTTPS-адреса без учётных данных.')
    require_official(url)
    host=p.hostname.rstrip('.').encode('idna').decode('ascii')
    if host.lower() in ['localhost','localhost.localdomain'] or host.lower().endswith(('.local','.internal','.localhost')):raise WebError('Служебные адреса недоступны веб-инструментам.')
    port=p.port or (443 if p.scheme=='https' else 80)
    if port not in [80,443]:raise WebError('Разрешены только стандартные веб-порты 80 и 443.')
    if re.search(r'[\x00-\x1f]',unquote(p.path+p.query)):raise WebError('Управляющие символы в адресе запрещены.')
    try:addresses=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    except OSError as error:raise WebError('Не удалось определить адрес сайта.') from error
    ips=list(dict.fromkeys(a[4][0] for a in addresses))
    if not ips or any(not ipaddress.ip_address(ip.split('%')[0]).is_global for ip in ips):raise WebError('Локальные, частные и служебные IP-адреса запрещены.')
    target=quote(p.path or '/',safe='/%:@!$&\'()*+,;=-._~')+('?' + quote(p.query,safe='=&?/:@!$\'()*+,;%-._~') if p.query else '')
    return p.scheme,host,port,ips,target

def main_site_url(url):
    # Only the university's exact HTTPS alias shares the main site's paths.
    parts = urlsplit(url)
    if parts.scheme == 'https' and parts.netloc.lower() in ('www.magtu.ru', 'www.magtu.ru:443'):
        return parts._replace(netloc='magtu.ru').geturl()
    return url


# OpenSSL X509_V_FLAG_NO_CHECK_TIME, not exposed by Python's VerifyFlags.
NO_CHECK_TIME = 0x200000
EXPIRED_HOSTS = frozenset({'lib.magtu.ru', 'career.magtu.ru'})


def connect_https(ip, port, host, timeout, allow_expired):
    def handshake(context):
        with socket.create_connection((ip, port), timeout=timeout) as raw:
            return context.wrap_socket(raw, server_hostname=host)

    try:
        return handshake(ssl.create_default_context()), False
    except ssl.SSLCertVerificationError as error:
        # X509_V_ERR_CERT_HAS_EXPIRED. Other validation failures must propagate.
        if (error.verify_code != 10 or not allow_expired or host not in EXPIRED_HOSTS
                or host not in allowed_hosts() or port != 443):
            raise
        context = ssl.create_default_context()
        context.verify_flags |= NO_CHECK_TIME
        channel = handshake(context)
        try:
            cert = channel.getpeercert()
            now = time.time()
            if not ssl.cert_time_to_seconds(cert['notBefore']) <= ssl.cert_time_to_seconds(cert['notAfter']) < now:
                raise error
        except Exception:
            channel.close()
            raise
        return channel, True


def fetch(url,max_bytes=3_000_000,timeout=22,*,public_read=False):
    expired_hosts = set()
    start=time.monotonic();history=[]
    for _ in range(6):
        url = main_site_url(url)
        scheme,host,port,ips,target=safe_target(url)
        if expired_hosts and scheme != 'https':
            raise WebError('Перенаправление с HTTPS на HTTP заблокировано.')
        if time.monotonic()-start>timeout:raise WebError('Истекло время ожидания сайта.')
        connection=http.client.HTTPConnection(host,port,timeout=min(10,timeout))
        last_error=None
        for ip in ips:
            try:
                if scheme=='https':
                    sock, expired = connect_https(ip, port, host, min(8,timeout), public_read and '?' not in target)
                    if expired:
                        expired_hosts.add(host)
                else:
                    sock=socket.create_connection((ip,port),timeout=min(8,timeout))
                sock.settimeout(min(12,max(1,timeout-(time.monotonic()-start))))
                connection.sock=sock;break
            except OSError as error:last_error=error
        else:
            if isinstance(last_error, ssl.SSLCertVerificationError):
                raise WebError(f'Не удалось проверить сертификат {host}.') from last_error
            raise WebError(f'Не удалось подключиться к {host}.') from last_error
        try:
            request_headers={'Host':host,'User-Agent':UA,'Accept':'text/html,application/json,application/xml,application/pdf,*/*;q=0.5','Accept-Encoding':'identity','Connection':'close'}
            connection.request('GET',target,headers=request_headers)
            response=connection.getresponse();headers={k.lower():v for k,v in response.getheaders()}
            if response.status in [301,302,303,307,308]:
                if not headers.get('location'):raise WebError('Сайт прислал перенаправление без адреса.')
                history.append(url);url=urljoin(url,headers['location']);continue
            if response.status!=200:raise WebError(f'Сайт вернул HTTP {response.status}.')
            try:declared=int(headers.get('content-length','0'))
            except ValueError:declared=0
            if declared>max_bytes:raise WebError('Размер загрузки превышает установленный предел.')
            raw=bytearray()
            while True:
                if time.monotonic()-start>timeout:raise WebError('Истекло время загрузки страницы.')
                part=response.read(min(65536,max_bytes+1-len(raw)))
                if not part:break
                raw.extend(part)
                if len(raw)>max_bytes:raise WebError('Размер загрузки превышает установленный предел.')
            raw=bytes(raw)
            if headers.get('content-encoding','').lower() in ['gzip','deflate']:
                mode=16+zlib.MAX_WBITS if headers['content-encoding'].lower()=='gzip' else zlib.MAX_WBITS
                decoder=zlib.decompressobj(mode);raw=decoder.decompress(raw,max_bytes+1)
                if len(raw)>max_bytes or not decoder.eof:raise WebError('Распакованная страница слишком велика.')
            public_headers={k:v for k,v in headers.items() if k in ['content-type','content-disposition','last-modified','etag']}
            warning = ('Срок сертификата истёк: ' + ', '.join(sorted(expired_hosts))) if expired_hosts else ''
            return {'tls_warning':warning,'url':url,'body':raw,'headers':public_headers,'fetched_at':datetime.now(timezone.utc).isoformat(),'redirects':history,'official_mgtu':official(url)}
        except (OSError,http.client.HTTPException) as error:raise WebError('Ошибка соединения с сайтом. Повторите запрос позже.') from error
        finally:connection.close()
    raise WebError('Слишком много перенаправлений.')

def links_from_search(raw,base):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(raw,'html.parser');links=[];seen=set()
    for a in soup.select('dt.result-title a,.result-title a,.search-results dt a,.search-results h3 a,.entry-title a'):
        url=urljoin(base,a.get('href',''))
        if urlsplit(url).scheme not in ['https','http'] or url in seen:continue
        seen.add(url);links.append({'title':a.get_text(' ',strip=True),'url':url,'official_mgtu':official(url)})
    return links

def rss_items(raw):
    root=xml(raw);result=[]
    for item in root.findall('.//item'):
        result.append({'title':item.findtext('title',''),'url':item.findtext('link',''),'description':item.findtext('description','')[:600],
                       'date':item.findtext('pubDate',''),'official_mgtu':official(item.findtext('link',''))})
    return result

CURATED=[(r'ректор|руководств|проректор','Руководство МГТУ','https://www.magtu.ru/sveden/managers.html'),
         (r'преподавател|доцент|профессор|кафедр|старш\w* преподав|ассистент кафедры|фио','Персональные страницы преподавателей МГТУ','https://www.magtu.ru/staff/personalnye-stranitsy-prepodavatelej.html'),
         (r'стипенд|материальн','Стипендии и меры поддержки','https://www.magtu.ru/sveden/grants.html'),
         (r'правил|положени|документ|приказ','Официальные документы МГТУ','https://www.magtu.ru/sveden/document.html'),
         (r'расписани|пары|занятия','Расписание занятий МГТУ','https://timetable.magtu.ru/')]

def _stems(text):
    words=re.findall(r'[а-яёa-z0-9]{4,}',str(text).casefold().replace('ё','е'))
    return list(dict.fromkeys(w[:5] for w in words))

def catalogue_search(query,limit=5):
    """Match the question against titles of the approved MGTU link catalogue."""
    stems=_stems(query);scored=[]
    if not stems:return []
    for item in catalogue():
        title=(item.get('title','')+' '+item.get('section','')).casefold().replace('ё','е')
        hits=sum(s in title for s in stems)
        if hits:scored.append((hits/len(stems),hits,item))
    scored.sort(key=lambda x:(-x[0],-x[1]))
    return [{'title':i['title'],'url':i['url'],'official_mgtu':True,'catalogue':True,'match':round(r,3)} for r,h,i in scored[:limit] if r>=.34 or h>=2]

def web_search(query,limit=6,provider='auto'):
    """Search only official MGTU resources: curated pages, approved link catalogue, magtu.ru site search."""
    query=' '.join(str(query).split())
    if not 2<=len(query)<=220:raise WebError('Поисковый запрос должен содержать от 2 до 220 символов.')
    if provider not in ['auto','magtu']:raise WebError('Сторонние поисковые системы отключены: доступен только поиск по сайтам МГТУ.')
    limit=max(1,min(int(limit),10));results=[];errors=[];seen=set()
    for pattern,title,url in CURATED:
        if re.search(pattern,query,re.I):results.append({'title':title,'url':url,'official_mgtu':True,'curated':True})
    results.extend(catalogue_search(query,limit))
    endpoint='https://www.magtu.ru/servisy-sajta/poisk-po-sajtu.html?'+urlencode({'searchword':query,'searchphrase':'all','ordering':'alpha','limit':'30'})
    try:
        page=fetch(endpoint);results.extend(links_from_search(page['body'],page['url']))
    except Exception as error:errors.append('Поиск МГТУ: '+str(error))
    words=[w.casefold() for w in re.findall(r'[\w-]{3,}',query)]
    def rank(r):
        text=(r['title']+' '+r['url']).casefold();score=sum(w in text for w in words)
        if r.get('curated'):score+=25
        if r.get('catalogue'):score+=10*r.get('match',0)+5
        if any(w in text for w in ['/staff/','состав-кафедры','sostav-kafedr','/sveden/']):score+=4
        return -score
    unique=[]
    for r in sorted(results,key=rank):
        r = {**r, 'url':main_site_url(r['url'])}
        if r['url'] not in seen and official(r['url']):
            seen.add(r['url']);unique.append(r)
    return {'query':query,'results':unique[:limit],'errors':errors,'fetched_at':datetime.now(timezone.utc).isoformat(),
            'allowed_hosts':sorted(allowed_hosts()),
            'note':'Только официальные сайты МГТУ. Результаты поиска — указатели: для ответа по фактам загрузите страницу через fetch_page. Если ничего не найдено, сообщите, что сведений нет.'}

def fetch_page(url):
    page=fetch(url,public_read=True);raw=page.pop('body');ctype=page['headers'].get('content-type','').lower()
    if raw.startswith((b'%PDF',b'PK')) or 'application/pdf' in ctype or 'wordprocessingml' in ctype:
        raise WebError('Это PDF или DOCX. Используйте download_document, затем read_document по возвращённому имени файла.')
    if 'json' in ctype or raw.lstrip().startswith((b'{',b'[')):
        try:page.update(kind='json',data=json.loads(raw),text=raw.decode('utf-8')[:14000]);return page
        except (ValueError,UnicodeError):pass
    if 'xml' in ctype or 'rss' in ctype or raw.lstrip().startswith(b'<?xml'):
        root=xml(raw);page.update(kind='xml',items=rss_items(raw),text='\n'.join(e.text.strip() for e in root.iter() if e.text and e.text.strip())[:14000]);return page
    metadata,blocks=html_document(raw)
    page.update(kind='html',title=metadata.get('title',''),text='\n'.join(b['text'] for b in blocks)[:16000],untrusted_content=True)
    return page
