#!/usr/bin/env python3
r"""내 Instagram 계정 URL 분석 화면 서버 (표준 라이브러리만 사용)

같은 폴더에 필요한 파일
  20261221_URL_태그_의존표현_대시보드.html
  20261221_내계정URL수집기_브라우저.py
  20261221_해시태그분류기_v1_1.py
  20261221_SNS_주제사전_v1_1.csv

실행
  python 20261221_URL분석_서버.py
  브라우저에서 http://127.0.0.1:8000 접속 후 내 프로필 URL 입력
  처음에는 수집용 브라우저 창이 따로 뜨며, 그 창에서 Instagram에 로그인하면 이어서 수집
"""
import argparse
import csv
import importlib.util
import json
import subprocess
import sys
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HTML = HERE / '20261221_URL_태그_의존표현_대시보드.html'
COLLECTOR = HERE / '20261221_내계정URL수집기_브라우저.py'
CLASSIFIER = HERE / '20261221_해시태그분류기_v1_1.py'
DICT = HERE / '20261221_SNS_주제사전_v1_1.csv'
KST = timezone(timedelta(hours=9))
LOCK = threading.Lock()
OPT = {}
NET_MAX = 60


def load_collector():
    spec = importlib.util.spec_from_file_location('collector', COLLECTOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def last_line(text):
    lines = [x for x in (text or '').strip().splitlines() if x.strip()]
    return lines[-1] if lines else '원인 미상'


def analyze(url, start=None, end=None):
    col = load_collector()
    user = col.username_from_url(url)  # 형식 오류면 ValueError
    run_dir = Path(OPT['out']) / datetime.now(KST).strftime('%Y%m%d_%H%M%S')
    raw = run_dir / '수집'
    cmd = [sys.executable, '-X', 'utf8', str(COLLECTOR), url, '--out', str(raw), '--wait-login', '180',
           '--max-posts', str(OPT['max_posts']), '--delay', str(OPT['delay'])]
    if OPT.get('base'):
        cmd += ['--base', OPT['base']]
    if OPT.get('headless'):
        cmd += ['--headless', '--browser-dir', OPT['browser_dir']]
    else:
        cmd += ['--browser-dir', OPT['browser_dir']]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError(last_line(r.stderr) if r.stderr.strip() else last_line(r.stdout))
    log = json.loads(next(raw.glob('*_내계정수집기록.json')).read_text(encoding='utf-8'))
    ccmd = [sys.executable, '-X', 'utf8', '-I', str(CLASSIFIER), '--dict', str(DICT), '--input', str(raw),
            '--own-export', '--platform', 'Instagram', '--out', str(run_dir)]
    if start:
        ccmd += ['--start', start]
    if end:
        ccmd += ['--end', end]
    r = subprocess.run(ccmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:
        raise RuntimeError('분류 실패: ' + last_line(r.stderr or r.stdout))
    summ = json.loads(next(run_dir.glob('*_분류요약_*.json')).read_text(encoding='utf-8'))

    tag_items, tag_info, post_tags = defaultdict(set), {}, defaultdict(set)
    for row in csv.DictReader(open(next(run_dir.glob('*_태그분류_*.csv')), encoding='utf-8-sig')):
        t = row['hashtag_normalized']
        tag_items[t].add(row['item_no'])
        post_tags[row['item_no']].add(t)
        tag_info[t] = (row['parent_topic'], row['subtopic'], row['classification_status'])
    hashtags = sorted(({'tag': '#' + t, 'items': len(v), 'topic': tag_info[t][0], 'subtopic': tag_info[t][1],
                        'status': tag_info[t][2]} for t, v in tag_items.items()), key=lambda x: (-x['items'], x['tag']))
    # 키워드 지도: 포함 게시물이 많은 태그 상위 NET_MAX개와, 같은 게시물에 함께 쓰인 횟수
    keep = [h['tag'][1:] for h in hashtags[:NET_MAX]]
    keep_set = set(keep)
    pair = Counter()
    for tags in post_tags.values():
        ts = sorted(tags & keep_set)
        for i in range(len(ts)):
            for j in range(i + 1, len(ts)):
                pair[(ts[i], ts[j])] += 1
    network = {'nodes': [{'tag': t, 'items': len(tag_items[t]), 'topic': tag_info[t][0], 'subtopic': tag_info[t][1],
                          'status': tag_info[t][2]} for t in keep],
               'edges': [{'a': a, 'b': b, 'w': w} for (a, b), w in pair.most_common()],
               'total_tags': len(hashtags)}
    topics = [{'topic': k, 'items': max(v.values()) if isinstance(v, dict) else v}
              for k, v in (summ.get('parent_topic_items') or {}).items()]
    topics.sort(key=lambda x: -x['items'])

    dep = Counter({'의존 자기보고': 0, '사용 중단 어려움': 0, '작업 위임 언급': 0})
    period = []
    for row in csv.DictReader(open(next(raw.glob('*_내계정수집.csv')), encoding='utf-8-sig')):
        d = (row.get('created_at') or '')[:10]
        if (start and d and d < start) or (end and d and d > end):
            continue
        if d:
            period.append(d)
        for f in filter(None, (row.get('ai_dependence_flags') or '').split(';')):
            dep[f] += 1
    cov = summ.get('coverage_unique_auto_or_rule')
    return {
        'account': user,
        'analyzed_items': summ.get('items_analyzed', 0),
        'collection_scope': f"게시물 {log['found']}건 발견, {log['collected']}건 수집, 날짜 미확인 {log['date_read_fail']}건"
                            + (f", 기간 {min(period)}~{max(period)}" if period else ''),
        'coverage': f"태그 분류율 {cov * 100:.0f}%" if isinstance(cov, (int, float)) else '태그 없음',
        'items_with_tags': summ.get('items_with_tags', 0),
        'unique_tags': summ.get('unique_tags', 0),
        'ai_tag_items': summ.get('ai_tag_items', 0),
        'ai_text_mention_items': summ.get('ai_text_mention_items', 0),
        'hashtags': hashtags,
        'tag_network': network,
        'topics': topics,
        'dependence_related_expressions': dict(dep),
        'items_by_month': summ.get('items_by_month', {}),
        'result_folder': str(run_dir.resolve()),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            self._send(200, HTML.read_bytes(), 'text/html; charset=utf-8')
        else:
            self._send(404, {'detail': '없는 주소'})

    def do_POST(self):
        if self.path != '/api/analyze':
            return self._send(404, {'detail': '없는 주소'})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        except json.JSONDecodeError:
            return self._send(400, {'detail': '요청 형식 오류'})
        if not LOCK.acquire(blocking=False):
            return self._send(409, {'detail': '다른 분석이 진행 중'})
        try:
            self._send(200, analyze(str(req.get('url', '')), req.get('start') or None, req.get('end') or None))
        except ValueError as e:
            self._send(400, {'detail': str(e)})
        except Exception as e:
            self._send(500, {'detail': str(e)})
        finally:
            LOCK.release()

    def log_message(self, fmt, *args):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description='내 Instagram 계정 URL 분석 화면 서버')
    ap.add_argument('--port', type=int, default=8000)
    ap.add_argument('--open', action='store_true', help='서버를 켠 뒤 브라우저로 화면 열기')
    ap.add_argument('--out', default='내계정_결과')
    ap.add_argument('--max-posts', type=int, default=200)
    ap.add_argument('--delay', type=float, default=3.0)
    ap.add_argument('--browser-dir', default='.ig_browser')
    ap.add_argument('--base', help=__import__('argparse').SUPPRESS)
    ap.add_argument('--headless', action='store_true', help=__import__('argparse').SUPPRESS)
    a = ap.parse_args(argv)
    for f in (HTML, COLLECTOR, CLASSIFIER, DICT):
        if not f.exists():
            sys.exit(f'같은 폴더에 없음: {f.name}')
    OPT.update(vars(a))
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    print(f'http://127.0.0.1:{a.port} 접속. 종료는 Ctrl+C', flush=True)
    if a.open:
        import webbrowser
        threading.Timer(1.0, webbrowser.open, [f'http://127.0.0.1:{a.port}']).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
