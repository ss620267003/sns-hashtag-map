#!/usr/bin/env python3
"""계정 기반 해시태그 주제 분류기 v1.1 · 표준 라이브러리만 사용

사용 예
  python 20261221_해시태그분류기_v1_1.py --dict 20261221_SNS_주제사전_v1_1.csv \
      --input 내보내기폴더_또는_파일 --account @내계정 --consent --participant P-001 --out 결과

  작성자 열이 없는 본인 계정 내보내기 파일은 --account 대신 --own-export 사용

v1.0 대비 변경
  - 붙여 쓴 해시태그 #가#나 의 두 번째 이후 태그 누락 수정
  - 계정 일치 검증 추가, 작성자 누락·다른 계정·기간 밖 사유별 집계
  - 열 이름 대응 확대: username·caption·media_type·timestamp 등
  - ID 없는 자료도 분석, ID가 있을 때만 플랫폼+유형+ID로 중복 제거
  - Meta 내보내기 JSON 추정 구조 읽기, 한글 깨짐 복원
  - 접미 규칙 suffix, 모호 태그 문맥 후보, AI 관련 태그 표시
  - 분류 결과와 요약에 계정명 대신 참여자 코드 사용
"""
import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = '1.1'
KST = timezone(timedelta(hours=9))
TAG_RE = re.compile(r'(?<![/&])#(\w+)')

ID_KEYS = ['item_id', 'post_id', 'comment_id', 'media_id', 'shortcode', 'id', '항목 id', '항목id']
AUTHOR_KEYS = ['username', 'author_id', 'author', 'handle', 'account', 'owner', 'owner_username',
               'user', 'user_name', '작성자', '계정', '아이디', 'profile_url']
DATE_KEYS = ['created_at', 'date', 'timestamp', 'taken_at', 'taken_at_timestamp', 'creation_timestamp', '날짜', '작성일']
TEXT_KEYS = ['text', 'caption', 'body', 'content', 'title', 'message', 'post', '내용']
TYPE_KEYS = ['item_type', 'type', 'media_type', 'post_type', 'category', '유형']
PLATFORM_KEYS = ['platform', 'channel', '플랫폼']

TYPE_MAP = {
    '게시물': {'post', 'posts', 'feed', 'photo', 'image', 'video', 'reel', 'reels', 'carousel', 'carousel_album',
             'igtv', 'status', '사진', '영상', '게시물', '릴스'},
    '댓글': {'comment', 'comments', 'reply', '댓글'},
    '공유': {'share', 'shares', 'regram', 'repost', '공유', '리그램'},
}

AI_TAGS = {'ai', 'chatgpt', '챗gpt', '챗지피티', 'gpt', 'openai', 'claude', 'claudeai', '클로드', 'gemini', 'geminiai',
           '제미나이', 'copilot', '코파일럿', 'githubcopilot', 'midjourney', '미드저니', 'stablediffusion', '스테이블디퓨전',
           'dalle', 'dalle3', '달리', 'firefly', 'adobefirefly', 'sora', 'soraai', 'suno', 'sunoai', 'cursorai', 'runwayai',
           'aiart', 'aiartwork', 'aiimage', 'aigenerated', 'generativeart', '생성형ai', '인공지능'}
AI_PREFIX = re.compile(r'^ai[가-힣]')
AI_TEXT = re.compile(r'chat\s*gpt|챗\s*gpt|챗지피티|claude|클로드|gemini|제미나이|copilot|코파일럿|midjourney|미드저니'
                     r'|(^|[^a-z])ai([^a-z]|$)|인공지능|생성형', re.I)


# ---------------------------------------------------------------- 공통 정규화
def norm_tag(tag):
    return re.sub(r'[_\s]+', '', unicodedata.normalize('NFKC', str(tag).lstrip('#')).casefold())


def norm_handle(s):
    s = str(s or '').strip().lower()
    s = re.sub(r'^https?://', '', s)
    s = re.sub(r'^www\.', '', s)
    s = re.sub(r'^(instagram\.com|facebook\.com|m\.facebook\.com)/', '', s)
    s = re.sub(r'[?#].*$', '', s)
    return s.rstrip('/').lstrip('@')


def norm_type(v):
    s = str(v or '').strip().lower()
    for k, vals in TYPE_MAP.items():
        if s in vals:
            return k
    return '' if not s else '기타'


def norm_date(v):
    s = str(v or '').strip()
    if re.fullmatch(r'\d{10}(\.\d+)?', s) or re.fullmatch(r'\d{13}', s):
        sec = int(s[:10])
        return datetime.fromtimestamp(sec, KST).strftime('%Y-%m-%d')
    m = re.match(r'^(\d{4})[-./](\d{1,2})[-./](\d{1,2})', s)
    if m:
        return f'{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'
    return ''


def fix_mojibake(s):
    """Meta 내보내기의 UTF-8 → Latin-1 잘못 해석 문자열 복원. 정상 한글은 그대로 반환"""
    if not isinstance(s, str) or not s or max(map(ord, s)) > 255 or s.isascii():
        return s, False
    try:
        fixed = s.encode('latin-1').decode('utf-8')
    except UnicodeError:
        return s, False
    return fixed, fixed != s


def fix_tree(obj, counter):
    if isinstance(obj, str):
        f, ch = fix_mojibake(obj)
        counter['fixed'] += ch
        return f
    if isinstance(obj, list):
        return [fix_tree(x, counter) for x in obj]
    if isinstance(obj, dict):
        return {k: fix_tree(v, counter) for k, v in obj.items()}
    return obj


def pick(low, keys):
    for k in keys:
        v = low.get(k)
        if v is not None and str(v).strip() != '':
            return v
    return ''


# ---------------------------------------------------------------- 읽기
def generic_record(raw, source):
    low = {str(k).strip().lower(): v for k, v in raw.items()}
    has_author_col = any(k in low for k in AUTHOR_KEYS)
    has_type_col = any(k in low for k in TYPE_KEYS)
    return {
        'id': str(pick(low, ID_KEYS)).strip(),
        'author': norm_handle(pick(low, AUTHOR_KEYS)),
        'date': norm_date(pick(low, DATE_KEYS)),
        'text': str(pick(low, TEXT_KEYS)),
        'type': norm_type(pick(low, TYPE_KEYS)) if has_type_col else '게시물',
        'platform': str(pick(low, PLATFORM_KEYS)).strip(),
        'source': source, 'author_col': has_author_col, 'type_col': has_type_col,
    }


def meta_walk(obj, ftype, source, out):
    """Meta 내보내기 추정 구조: creation_timestamp·timestamp와 title·post·Comment 값을 가진 객체"""
    if isinstance(obj, list):
        for x in obj:
            meta_walk(x, ftype, source, out)
        return
    if not isinstance(obj, dict):
        return
    ts = obj.get('creation_timestamp', obj.get('timestamp'))
    text = ''
    if isinstance(obj.get('title'), str):
        text = obj['title']
    elif isinstance(obj.get('data'), list):
        text = ' '.join(d.get('post', '') for d in obj['data'] if isinstance(d, dict) and isinstance(d.get('post'), str))
    smd = obj.get('string_map_data')
    if isinstance(smd, dict):
        for key in ('Comment', '댓글', 'Text'):
            if isinstance(smd.get(key), dict) and isinstance(smd[key].get('value'), str):
                text = smd[key]['value']
                ts = (smd.get('Time') or smd.get('시간') or {}).get('timestamp', ts)
                break
    if ts is not None and text:
        out.append({'id': '', 'author': '', 'date': norm_date(ts), 'text': text, 'type': ftype,
                    'platform': '', 'source': source, 'author_col': False, 'type_col': False})
        return  # 상위 객체에서 읽었으면 하위 media 목록은 다시 읽지 않음
    for v in obj.values():
        if isinstance(v, (list, dict)):
            meta_walk(v, ftype, source, out)


def read_file(path, diag):
    name = path.name
    if path.suffix.lower() == '.csv':
        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = [generic_record(r, name) for r in csv.DictReader(f)]
        diag['files'].append({'file': name, 'reader': 'csv', 'records': len(rows)})
        return rows
    if path.suffix.lower() != '.json':
        return []
    cnt = Counter()
    data = fix_tree(json.loads(path.read_text(encoding='utf-8')), cnt)
    flat = data if isinstance(data, list) else (data.get('items') or data.get('data') if isinstance(data, dict) else None)
    if isinstance(flat, list) and flat and all(isinstance(x, dict) for x in flat) \
            and any(k.lower() in TEXT_KEYS for x in flat[:5] for k in x):
        rows = [generic_record(r, name) for r in flat]
        reader = 'json'
    else:
        ftype = '댓글' if 'comment' in name.lower() else '게시물'
        rows = []
        meta_walk(data, ftype, name, rows)
        reader = 'meta_export_heuristic'
    diag['files'].append({'file': name, 'reader': reader, 'records': len(rows), 'mojibake_fixed_strings': cnt['fixed']})
    return rows


def read_inputs(paths, diag):
    rows = []
    for p in paths:
        p = Path(p)
        files = sorted(x for x in p.rglob('*') if x.suffix.lower() in ('.json', '.csv')) if p.is_dir() else [p]
        for f in files:
            rows.extend(read_file(f, diag))
    return rows


# ---------------------------------------------------------------- 사전과 분류
def load_dictionary(path):
    exact, amb, suffix = defaultdict(list), defaultdict(list), []
    with open(path, encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            mt = row['match_type']
            key = norm_tag(row['tag'])
            if not key:
                raise ValueError('빈 해시태그 행')
            if mt in ('exact', 'alias'):
                exact[key].append(row)
            elif mt == 'ambiguous':
                amb[key].append(row)
            elif mt == 'suffix':
                suffix.append((key, row))
            else:
                raise ValueError('잘못된 match_type: ' + mt)
    suffix.sort(key=lambda x: -len(x[0]))
    version = row['dictionary_version'] if 'row' in locals() else ''
    return exact, amb, suffix, version


def classify_item(tags_norm, exact, amb, suffix):
    """태그 목록 전체를 보고 분류. 반환: {태그: [(row|None, method, status, detail)]}"""
    res, parents = {}, set()
    for t in tags_norm:
        if t in exact:
            res[t] = [(r, r['match_type'], '자동 분류', '사전 일치') for r in exact[t]]
        elif t not in amb:
            for key, r in suffix:
                if t.endswith(key) and len(t) > len(key):
                    res[t] = [(r, 'suffix', '규칙 추정', '접미 ' + key)]
                    break
        for r, *_ in res.get(t, []):
            parents.add(r['parent_topic'])
    for t in tags_norm:
        if t in res:
            continue
        if t in amb:
            ctx = [r for r in amb[t] if r['parent_topic'] in parents]
            if ctx:
                res[t] = [(r, 'ambiguous', '문맥 후보', '같은 항목 태그의 대분류 일치') for r in ctx]
            else:
                res[t] = [(r, 'ambiguous', '검토 필요', '문맥 근거 없음') for r in amb[t]]
        else:
            res[t] = [(None, 'none', '미분류', '')]
    return res


def is_ai_tag(t):
    return t in AI_TAGS or bool(AI_PREFIX.match(t))


# ---------------------------------------------------------------- 실행
def main():
    ap = argparse.ArgumentParser(description='계정 기반 해시태그 주제 분류기 v' + VERSION)
    ap.add_argument('--dict', required=True)
    ap.add_argument('--input', required=True, action='append', help='파일 또는 폴더, 여러 번 지정 가능')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--account', help='대상 계정 @아이디 또는 프로필 주소')
    g.add_argument('--own-export', action='store_true', help='작성자 열이 없는 본인 계정 내보내기')
    ap.add_argument('--consent', action='store_true', help='다른 계정 자료일 때 연구 참여 동의 확인. --own-export면 불필요')
    ap.add_argument('--participant', default='내계정', help='다른 참여자 자료면 P-001 형식 코드')
    ap.add_argument('--platform', default='Instagram')
    ap.add_argument('--start', default='')
    ap.add_argument('--end', default='')
    ap.add_argument('--out', default='결과')
    a = ap.parse_args()

    if not a.consent and not a.own_export:
        sys.exit('--consent 없이는 실행하지 않음: 본인 계정 또는 연구 참여 동의 계정 확인 필요')
    if a.participant.startswith('@') or re.search(r'[./]', a.participant):
        sys.exit('참여자 코드에 @아이디나 주소 형태 사용 불가')
    if a.start and a.end and a.start > a.end:
        a.start, a.end = a.end, a.start

    exact, amb, suffix, dver = load_dictionary(a.dict)
    diag = {'files': []}
    rows = read_inputs(a.input, diag)
    hnd = norm_handle(a.account) if a.account else ''
    any_author_col = any(r['author_col'] for r in rows)
    if a.account and not any_author_col:
        print('경고: 작성자 열이 있는 자료가 없음. 본인 내보내기 파일이면 --own-export 사용', file=sys.stderr)

    excl = Counter()
    seen, items = set(), []
    dup_text = Counter()
    for r in rows:
        if r['platform'] and r['platform'].lower() != a.platform.lower():
            excl['다른 플랫폼'] += 1; continue
        if not r['type']:
            excl['유형 확인 불가'] += 1; continue
        if not a.own_export:
            if not r['author']:
                excl['작성자 누락'] += 1; continue
            if r['author'] != hnd:
                excl['다른 계정'] += 1; continue
        if a.start or a.end:
            d = r['date']
            if not d or (a.start and d < a.start) or (a.end and d > a.end):
                excl['기간 밖'] += 1; continue
        if r['id']:
            key = (a.platform, r['type'], r['id'])
            if key in seen:
                excl['중복 ID'] += 1; continue
            seen.add(key)
        dup_text[(r['type'], r['date'], r['text'])] += 1
        items.append(r)
    dup_candidates = sum(c - 1 for c in dup_text.values() if c > 1)

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(KST).strftime('%Y%m%d')
    tag_path = out / f'{stamp}_태그분류_{a.participant}.csv'
    fields = ['participant', 'item_no', 'item_type', 'created_date', 'hashtag_original', 'hashtag_normalized',
              'topic_id', 'parent_topic', 'subtopic', 'classification_method', 'classification_status',
              'rule_detail', 'ai_related', 'dictionary_version', 'classifier_version']

    tag_items = defaultdict(set)      # 정규화 태그 → 항목 번호
    tag_occ = Counter()
    tag_status = {}
    topic_items = defaultdict(set)    # (parent, subtopic, 확정여부) → 항목
    parent_items = defaultdict(set)
    month_items = Counter()
    ai_tag_items, ai_text_items, tagged = set(), set(), 0
    with open(tag_path, 'w', encoding='utf-8-sig', newline='') as fout:
        w = csv.DictWriter(fout, fieldnames=fields); w.writeheader()
        for no, it in enumerate(sorted(items, key=lambda x: (x['date'] or '9999', x['text'])), 1):
            month_items[it['date'][:7] or '날짜 미상'] += 1
            if AI_TEXT.search(it['text']):
                ai_text_items.add(no)
            found = TAG_RE.findall(it['text'] or '')
            uniq = {}
            for t in found:
                tag_occ[norm_tag(t)] += 1
                uniq.setdefault(norm_tag(t), t)
            if uniq:
                tagged += 1
            res = classify_item(list(uniq), exact, amb, suffix)
            for tn, orig in uniq.items():
                tag_items[tn].add(no)
                ai = is_ai_tag(tn)
                if ai:
                    ai_tag_items.add(no)
                for r, method, status, detail in res[tn]:
                    tag_status.setdefault(tn, status)
                    if r is not None and status in ('자동 분류', '규칙 추정', '문맥 후보'):
                        topic_items[(r['parent_topic'], r['subtopic'], status == '자동 분류')].add(no)
                        parent_items[(r['parent_topic'], status == '자동 분류')].add(no)
                    w.writerow({'participant': a.participant, 'item_no': no, 'item_type': it['type'],
                                'created_date': it['date'], 'hashtag_original': '#' + orig, 'hashtag_normalized': tn,
                                'topic_id': r['topic_id'] if r else '', 'parent_topic': r['parent_topic'] if r else '',
                                'subtopic': r['subtopic'] if r else '', 'classification_method': method,
                                'classification_status': status, 'rule_detail': detail, 'ai_related': '예' if ai else '',
                                'dictionary_version': dver, 'classifier_version': VERSION})

    status_tags = Counter(tag_status.values())
    status_occ = Counter()
    for tn, s in tag_status.items():
        status_occ[s] += tag_occ[tn]
    n_unique = len(tag_status)
    parents = sorted({p for p, _ in parent_items})
    summary = {
        'classifier_version': VERSION, 'dictionary_version': dver, 'participant': a.participant,
        'platform': a.platform, 'mode': '본인 내보내기' if a.own_export else '계정 대조',
        'period': f'{a.start or "처음"} ~ {a.end or "끝"}' if (a.start or a.end) else '전체',
        'files': diag['files'],
        'records_read': len(rows), 'excluded': dict(excl), 'items_analyzed': len(items),
        'duplicate_candidates_without_id': dup_candidates,
        'items_with_tags': tagged, 'unique_tags': n_unique, 'tag_occurrences': sum(tag_occ.values()),
        'tag_status_unique': dict(status_tags),
        'coverage_unique_auto': round(status_tags['자동 분류'] / n_unique, 4) if n_unique else None,
        'coverage_unique_auto_or_rule': round((status_tags['자동 분류'] + status_tags['규칙 추정']) / n_unique, 4) if n_unique else None,
        'coverage_occurrence_auto': round(status_occ['자동 분류'] / sum(tag_occ.values()), 4) if tag_occ else None,
        'parent_topic_items': {p: {'자동 분류': len(parent_items[(p, True)]),
                                   '자동 분류 + 규칙·문맥': len(parent_items[(p, True)] | parent_items[(p, False)])}
                               for p in parents},
        'unclassified_top': [{'tag': '#' + t, 'items': len(tag_items[t])}
                             for t in sorted((t for t, s in tag_status.items() if s == '미분류'),
                                             key=lambda t: (-len(tag_items[t]), t))[:30]],
        'review_needed': ['#' + t for t, s in tag_status.items() if s in ('검토 필요', '문맥 후보')],
        'ai_tag_items': len(ai_tag_items), 'ai_text_mention_items': len(ai_text_items),
        'items_by_month': dict(sorted(month_items.items())),
        'note': '주제별 항목 수는 복수 분류 집계로 합계가 분석 항목 수보다 클 수 있음. AI 관련은 언급·태그 표시이며 사용 사실이 아님',
    }
    (out / f'{stamp}_분류요약_{a.participant}.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ('records_read', 'excluded', 'items_analyzed', 'unique_tags',
                                              'tag_status_unique', 'coverage_unique_auto_or_rule')}, ensure_ascii=False))
    print('저장:', tag_path)


if __name__ == '__main__':
    main()
