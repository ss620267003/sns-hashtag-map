# Instagram 해시태그 키워드 지도

내 Instagram 프로필 주소를 넣으면 내가 쓴 해시태그를 주제별로 분류하고, 같은 게시물에 함께 쓴 태그를 지도로 그리는 도구

## 테스트 방법

1. [Releases](https://github.com/ss620267003/sns-hashtag-map/releases)에서 `sns-hashtag-map-url-v1.zip` 내려받기 후 압축 풀기
2. Python 3.9 이상 설치: https://www.python.org/downloads/ (Windows는 "Add python.exe to PATH" 체크)
3. Windows는 `run_windows.bat`, Mac은 `run_mac.command` 더블클릭
4. 열린 화면에 `https://instagram.com/계정명` 입력
5. 처음에는 수집용 브라우저 창이 뜸. 그 창에서 Instagram에 로그인하면 수집 시작

처음 실행 때 필요한 구성요소를 자동으로 설치하므로 몇 분 걸림

## 동작

- 로그인한 본인 계정의 프로필 주소만 분석
- 테스터 PC에서 수집하며 외부 서버로 보내지 않음
- 캡션 원문은 저장하지 않고 해시태그, 날짜, 유형, 의존 관련 표현 유형만 남김
- 의존 관련 표현은 정해 둔 표현 규칙의 출현 건수이며 의존도 측정값이 아님

## 폴더

- `app/` 실행 꾸러미 원본
