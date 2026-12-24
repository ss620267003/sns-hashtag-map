#!/usr/bin/env python3
"""내 Instagram 공개 계정 URL 수집기 (브라우저 방식, Meta 개발자 등록 불필요)

동작
- 내 PC의 브라우저 창을 띄워 Instagram에 직접 로그인한 상태로, 입력한 프로필 URL의 게시물을 차례로 연다
- 로그인한 계정의 프로필인지 '프로필 편집' 버튼으로 확인하고, 아니면 중단
- 게시물마다 해시태그, 게시 날짜, 유형만 남기고 캡션 원문은 저장하지 않음
  캡션 본문에 AI 언급이 있으면 표시어 ' AI'만 덧붙여 분류기의 AI 언급 집계에 반영
- 결과 CSV에는 계정 이름과 게시물 주소를 넣지 않음

준비 (처음 한 번)
  pip install playwright
  python -m playwright install chromium

실행
  python 20261221_내계정URL수집기_브라우저.py https://www.instagram.com/내계정/ --out 수집결과
  처음 실행 때 뜬 브라우저 창에서 Instagram에 로그인한 뒤 명령 창에서 Enter
  로그인 상태는 --browser-dir 폴더에 남아 다음 실행부터는 로그인 생략

주의
- 자동으로 페이지를 여는 방식이라 Instagram이 일시적으로 접속을 제한할 수 있음. 기본 간격 3초, 최대 200건
- 화면 구조가 바뀌면 캡션이나 날짜를 못 읽을 수 있음. 실패 건수는 수집기록에 남음
"""
import argparse
import csv
import json
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
BASE = 'https://www.instagram.com'
TAG_RE = re.compile(r'(?<![/&])#(\w+)')
AI_TEXT = re.compile(r'chat\s*gpt|챗\s*gpt|챗지피티|claude|클로드|gemini|제미나이|copilot|코파일럿|midjourney|미드저니'
                     r'|(^|[^a-z])ai([^a-z]|$)|인공지능|생성형', re.I)
AI_WORD = r'(?:(?<![a-z])ai(?![a-z])|chat\s*gpt|gpt|챗\s*gpt|챗지피티|claude|클로드|gemini|제미나이|copilot|코파일럿|인공지능)'
DEPENDENCE = {
    '의존 자기보고': re.compile(AI_WORD + r'[\s\S]{0,15}(없이는|없으면|없인)|' + AI_WORD + r'[\s\S]{0,10}(의존(?!성)|중독)', re.I),
    '사용 중단 어려움': re.compile(r'끊기\s*어렵|못\s*끊|끊을\s*수가?\s*없|안\s*쓰면\s*불안|계속\s*쓰게', re.I),
    '작업 위임 언급': re.compile(AI_WORD + r'[\s\S]{0,12}(대신|맡겨|맡김|맡겼|시켜|시킴|시켰|써\s*줬|써줌|만들어\s*줬|짜\s*줬|해\s*줬)|'
                          + AI_WORD + r'\s*(으로|로)[\s\S]{0,10}(만들었|만듦|작성했|썼다|짰다|그렸)', re.I),
}
AI_ANY = re.compile(AI_WORD, re.I)


def dependence_flags(caption):
    """AI 언급이 있는 캡션에서 의존 관련 표현 유형만 반환. 원문은 저장하지 않음"""
    body = TAG_RE.sub(' ', caption or '')
    if not AI_ANY.search(body):
        return ''
    return ';'.join(k for k, rx in DEPENDENCE.items() if rx.search(body))


POST_RE = re.compile(r'/(?:[^/?#]+/)?(p|reel)/([A-Za-z0-9_-]+)/?')
USER_RE = re.compile(r'^[a-z0-9._]{1,30}$')
EDIT_SELECTORS = ['a[href*="/accounts/edit"]', 'text=프로필 편집', 'text=Edit profile']


def username_from_url(raw):
    s = raw.strip()
    if s.startswith('@'):
        s = s[1:]
    elif '://' in s or s.startswith('www.') or s.startswith('instagram.com'):
        from urllib.parse import urlparse
        u = urlparse(s if '://' in s else 'https://' + s)
        host = (u.hostname or '').lower()
        if not (host == 'instagram.com' or host.endswith('.instagram.com') or host in ('127.0.0.1', 'localhost')):
            raise ValueError(f'Instagram 주소가 아님: {raw}')
        parts = [p for p in u.path.split('/') if p]
        if len(parts) != 1:
            raise ValueError(f'프로필 주소만 입력: {raw}')
        s = parts[0].lstrip('@')
    s = s.lower()
    if not USER_RE.match(s):
        raise ValueError(f'계정 이름 형식 오류: {raw}')
    return s


def minimize(caption):
    """캡션에서 해시태그만 남기고, 본문에 AI 언급이 있으면 표시어를 덧붙인다."""
    caption = caption or ''
    tags = TAG_RE.findall(caption)
    body = TAG_RE.sub(' ', caption)
    out = ' '.join('#' + t for t in tags)
    if AI_TEXT.search(body):
        out = (out + ' AI').strip()
    return out


def caption_from_og(content):
    """og:description 예: '12 likes, 1 comments - user on December 10, 2026: "캡션".'"""
    if not content:
        return ''
    m = re.search(r':\s*["\u201c](.*)["\u201d]\s*\.?\s*$', content, re.S)
    return m.group(1) if m else ''


def to_kst(iso):
    if not iso:
        return ''
    try:
        return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone(KST).isoformat(timespec='seconds')
    except ValueError:
        return ''


def is_owner(page):
    for sel in EDIT_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
    return False


def collect_links(page, user, max_posts, pause):
    links, idle = [], 0
    while len(links) < max_posts and idle < 3:
        before = len(links)
        for href in page.eval_on_selector_all('a[href]', 'els => els.map(e => e.getAttribute("href"))'):
            m = POST_RE.search(href or '')
            if not m:
                continue
            owner = href.strip('/').split('/')[0] if href.strip('/').split('/')[0] not in ('p', 'reel') else user
            if owner.lower() != user:
                continue
            key = (m.group(1), m.group(2))
            if key not in links:
                links.append(key)
        idle = idle + 1 if len(links) == before else 0
        page.mouse.wheel(0, 4000)
        time.sleep(pause)
    return links[:max_posts]


def read_post(page, base, kind, code, wait_ms):
    page.goto(f'{base}/{kind}/{code}/', wait_until='domcontentloaded')
    try:
        page.wait_for_selector('time[datetime]', timeout=wait_ms)
    except Exception:
        pass
    og = page.locator('meta[property="og:description"]')
    caption = caption_from_og(og.first.get_attribute('content') if og.count() else '')
    if not caption:
        h1 = page.locator('h1')
        caption = h1.first.inner_text() if h1.count() else ''
    t = page.locator('time[datetime]')
    created = to_kst(t.first.get_attribute('datetime') if t.count() else '')
    return caption, created


def main(argv=None):
    ap = argparse.ArgumentParser(description='내 Instagram 공개 계정 URL 수집기 (브라우저 방식)')
    ap.add_argument('url', help='내 프로필 주소 또는 @아이디')
    ap.add_argument('--out', default='수집결과')
    ap.add_argument('--max-posts', type=int, default=200)
    ap.add_argument('--delay', type=float, default=3.0, help='게시물 사이 대기 초')
    ap.add_argument('--browser-dir', default='.ig_browser', help='로그인 상태를 남길 폴더')
    ap.add_argument('--wait-login', type=int, default=0, help='Enter 대신 브라우저 창 로그인을 이 초만큼 기다림')
    ap.add_argument('--headless', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--base', default=BASE, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        user = username_from_url(a.url)
    except ValueError as e:
        sys.exit(str(e))
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit('playwright 필요: pip install playwright 후 python -m playwright install chromium')

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(KST).strftime('%Y%m%d')
    rec = {'started_at': datetime.now(KST).isoformat(timespec='seconds'),
           'stored_fields': ['item_id', 'created_at', 'media_type', 'caption(해시태그와 AI 언급 표시만)', 'platform', 'ai_dependence_flags(표현 유형만)'],
           'max_posts': a.max_posts, 'delay_sec': a.delay}
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(a.browser_dir, headless=a.headless, locale='ko-KR')
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(a.base + '/', wait_until='domcontentloaded')
        time.sleep(2)
        if page.locator('input[name="username"]').count() > 0 and a.wait_login and not a.headless:
            print(f'브라우저 창에서 Instagram에 로그인. 최대 {a.wait_login}초 대기', flush=True)
            for _ in range(a.wait_login // 2):
                time.sleep(2)
                try:
                    if page.locator('input[name="username"]').count() == 0:
                        break
                except Exception:
                    pass
            time.sleep(3)
        if page.locator('input[name="username"]').count() > 0:
            if a.headless or a.wait_login or not sys.stdin.isatty():
                ctx.close(); sys.exit('로그인 필요. 뜬 브라우저 창에서 Instagram에 로그인한 뒤 다시 실행')
            input('브라우저 창에서 Instagram에 로그인한 뒤 여기서 Enter: ')
        page.goto(f'{a.base}/{user}/', wait_until='domcontentloaded')
        time.sleep(3)
        if not is_owner(page):
            ctx.close()
            sys.exit(f'{user}은 지금 로그인한 계정의 프로필이 아님. 본인 계정 URL만 수집')
        links = collect_links(page, user, a.max_posts, 1.5)
        print(f'게시물 {len(links)}건 발견. 수집 시작, 간격 약 {a.delay:.0f}초')
        rows, fails = [], 0
        for i, (kind, code) in enumerate(links, 1):
            try:
                caption, created = read_post(page, a.base, kind, code, 8000)
            except Exception:
                caption, created = '', ''
            if not created:
                fails += 1
            rows.append({'item_id': i, 'created_at': created, 'media_type': '릴스' if kind == 'reel' else '게시물',
                         'caption': minimize(caption), 'platform': 'Instagram',
                         'ai_dependence_flags': dependence_flags(caption)})
            print(f'\r{i}/{len(links)}', end='', flush=True)
            time.sleep(a.delay + random.uniform(0, 1.5))
        print()
        ctx.close()

    path = out / f'{stamp}_내계정수집.csv'
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['item_id', 'created_at', 'media_type', 'caption', 'platform', 'ai_dependence_flags'])
        w.writeheader(); w.writerows(rows)
    rec.update({'found': len(links), 'collected': len(rows), 'date_read_fail': fails,
                'with_tags': sum(1 for r in rows if '#' in r['caption']),
                'finished_at': datetime.now(KST).isoformat(timespec='seconds'), 'file': path.name})
    (out / f'{stamp}_내계정수집기록.json').write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(rec, ensure_ascii=False))


if __name__ == '__main__':
    main()
