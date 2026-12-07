# 맥 복귀 체크리스트 (야간 리눅스 작업 이후)

리눅스 서버에서 확인한 것과 맥에서만 가능한 것을 나눠 적는다. 근거: `.overnight/LEDGER.json` history, `docs/audit-opus-redteam.md`, `docs/audit-round2-opus.md`.

## 리눅스에서 이미 확인함 (재확인 불필요)
- `.swift` 112개 문법 파싱 통과(Swift 6.1.2).
- Darwin 심볼만 치환한 복사본에서 MCP 30/30, Search 55/55 통과.
- Core 27개 중 `hangulNFD` 1개 실패는 리눅스 파일시스템 차이다. 맥에서 통과해야 한다.
- 포스터 HTML 태그 균형·이미지/QR 경로·alt·중복 id 점검 통과. 최소 글자 16.5px(각주).

## 리눅스에서 못 한 것 (맥에서 반드시)
1. `git pull` 후 `scripts/check.sh full` (Planner·Runtime·App·네이티브 앱은 타입 체크조차 못 했다).
2. `swift test`로 실제 테스트 수를 확인하고, 포스터의 **665**(품질 카드·푸터)를 그 숫자로 맞춘다(P-7).
3. 포스터 PDF 재생성: HTML을 Chrome으로 열어 A1(594×841mm), 여백 0, 배경 그래픽 켜서 PDF 저장 → `docs/poster/symbio-poster-a1.pdf`, 미리보기 PNG도 갱신.
4. PDF 확인: 1쪽, 폰트 서브셋 포함, QR 주소 줄바꿈(`github.com/aidenselfin/` / `Mac-Command-Assistant`), 오른쪽 열 간격.
5. 인쇄소에는 HTML이 아니라 **PDF**를 넘긴다.

## 시연 직전 (10분)
1. 이 브랜치를 main에 병합 → 맥 main에서 pull → `native-preview/install-app.sh`.
2. 시스템 설정 > 개인정보 보호에서 **마이크·입력 모니터링** 켜짐 확인(재서명 후 빠질 수 있다).
3. 시연 `config.json`: 허용 폴더 = 작은 시연 폴더 하나, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`. 시연 파일은 .pdf/.hwp/.txt/.md(한글 이름 1개 포함). `.rtfd`·`.pages`는 쓰지 않는다.
4. 리허설: 파일 놓기 → 10분 방치 → 다른 파일 놓기 → 새 칩이 보이는지(R3).
5. 리허설: 긴 명령 중 "취소" → 2~3초 안에 "준비됨"으로 돌아오는지. 시연 중에는 취소·⌘⇧O를 누르지 않는다.
6. 상자 칩을 바탕화면으로 끌어 원본이 남는지 확인(P0).
7. 막히면 ⋯ → "연결 다시 시작", 그래도 안 되면 메뉴 막대 → 종료 → 다시 열기.

## 보류 항목
- `.failure` 후 1회 자동 재시작: 감사상 선택 사항이라 보류.
- P2-i(stdout 순서): 실측 문제 없음, 시연 뒤로 미룸.
