"""실행 꾸러미 시작 파일: 필요한 구성요소를 확인·설치한 뒤 분석 화면을 연다"""
import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def pip_install(pkg):
    print(f'{pkg} 설치 중. 처음 한 번만 진행')
    r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--user', pkg])
    if r.returncode:
        sys.exit(f'{pkg} 설치 실패. 인터넷 연결을 확인한 뒤 다시 실행')


def chromium_ready():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


def main():
    if sys.version_info < (3, 9):
        sys.exit('Python 3.9 이상 필요: https://www.python.org/downloads/')
    if importlib.util.find_spec('playwright') is None:
        pip_install('playwright')
        importlib.invalidate_caches()
    if not chromium_ready():
        print('수집용 브라우저 구성요소 설치 중. 처음 한 번만 진행, 몇 분 걸릴 수 있음')
        if subprocess.run([sys.executable, '-m', 'playwright', 'install', 'chromium']).returncode:
            sys.exit('브라우저 구성요소 설치 실패. 인터넷 연결을 확인한 뒤 다시 실행')
    spec = importlib.util.spec_from_file_location('url_server', HERE / '20261221_URL분석_서버.py')
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    print('분석 화면을 엽니다. 이 창을 닫으면 분석 화면도 멈춥니다')
    srv.main(['--open', '--out', str(HERE / '분석결과'), '--browser-dir', str(HERE / '.ig_browser')] + sys.argv[1:])


if __name__ == '__main__':
    main()
