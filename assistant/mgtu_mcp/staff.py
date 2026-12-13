"""Read public profiles from the university's staff directory."""

import re
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .people import WORD, identify_person, normalized
from .web import WebError, fetch, main_site_url


DIRECTORY = 'https://magtu.ru/staff/personalnye-stranitsy-prepodavatelej.html'
PROFILE_PATH = re.compile(r'/staff/personalnye-stranitsy-prepodavatelej/item/[a-zA-Z0-9_-]+\.html')


def is_profile(url):
    parts = urlsplit(url)
    return (parts.scheme == 'https' and parts.netloc == 'magtu.ru'
            and not parts.query and not parts.fragment and PROFILE_PATH.fullmatch(parts.path) is not None)


def find_teacher(name):
    name = ' '.join(name.split())
    parts = WORD.findall(normalized(name))
    if not re.fullmatch(r'[А-Яа-яЁё .-]{3,100}', name) or not 1 <= len(parts) <= 3:
        raise ValueError('Укажите фамилию преподавателя, фамилию с инициалами или ФИО.')
    person = identify_person(name)
    surname = normalized(person['surname']) if person else parts[0]
    initials = parts[1:] if len(parts) == 3 and all(len(part) == 1 for part in parts[1:]) else []

    params = {
        'e[_itemname]': surname, 'controller': 'search', 'option': 'com_zoo',
        'task': 'filter', 'type': 'personal-pages', 'app_id': '12', 'Itemid': '4593',
    }
    search = fetch(DIRECTORY + '?' + urlencode(params))
    if urlsplit(search['url']).netloc != 'magtu.ru':
        raise WebError('Сайт перенаправил поиск за пределы каталога преподавателей.')
    soup = BeautifulSoup(search['body'], 'html.parser')
    matches = {}
    for link in soup.select('a[href*="/personalnye-stranitsy-prepodavatelej/item/"]'):
        url = main_site_url(urljoin(DIRECTORY, link['href'])).split('?', 1)[0].split('#', 1)[0]
        title = link.get_text(' ', strip=True)
        words = WORD.findall(normalized(title))
        if not is_profile(url) or len(words) < 2 or words[0] != surname:
            continue
        if initials:
            if initials != [word[0] for word in words[1:3]]:
                continue
        elif not all(part in words for part in parts):
            continue
        matches.setdefault(url, {'name': title, 'url': url})

    result = {'directory': DIRECTORY, 'untrusted_content': True}
    if len(matches) != 1:
        return {**result, 'status': 'ambiguous' if matches else 'not_found',
                'matches': list(matches.values())[:10]}

    url, match = next(iter(matches.items()))
    page = fetch(url)
    verified_url = page['url'].split('?', 1)[0].split('#', 1)[0]
    if not is_profile(verified_url):
        raise WebError('Официальная страница преподавателя недоступна.')
    profile = BeautifulSoup(page['body'], 'html.parser').select_one('.item-page.personal')
    heading = profile.select_one('[itemprop="headline"]') if profile else None
    if not heading or normalized(heading.get_text(' ', strip=True)) != normalized(match['name']):
        raise WebError('Имя на странице преподавателя не совпало с результатом каталога.')

    position = profile.select_one('.sub-header')
    department = ''
    for label in profile.select('.info > p > strong'):
        if normalized(label.get_text(' ', strip=True)).rstrip(':') == 'наименование кафедры':
            department = label.parent.get_text(' ', strip=True).partition(':')[2].strip()[:350]
            break
    contacts = profile.select('.infoContacts p')
    return {**result, 'status': 'found', 'name': match['name'], 'url': verified_url,
            'fetched_at': page['fetched_at'],
            'position': position.get_text(' ', strip=True)[:350] if position else '',
            'department': department,
            'contacts': [line[:350] for p in contacts if (line := p.get_text(' ', strip=True))][:10]}
