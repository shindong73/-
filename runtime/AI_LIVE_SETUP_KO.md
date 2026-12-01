# PRISM AI 속보 전환
- GitHub Secret: OPENAI_API_KEY. Cloudflare Secrets: YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN, 기존 GITHUB_DISPATCH_TOKEN.
- Google OAuth 앱은 장기 운영용 게시 상태여야 함. 테스트 상태의 갱신 토큰은 7일 만료 가능.
- main 반영 후 Cloudflare Worker의 minute-dispatch.mjs도 별도로 배포해야 한다. GitHub 푸시만으로 Worker가 자동 배포되지 않는다.
- Worker가 인증된 채널의 liveBroadcasts active 목록에서 실제 live를 확인한 경우에만 ai_live 워크플로를 요청한다. OAuth 오류 시 수집하지 않는다.
- 기존 5분 GitHub 스케줄과 과거 Worker의 live 요청은 AI 수집하지 않도록 변경. 수동/테스트는 계속 사용 가능.
- gpt-6-luna Responses API, 10개 신규 기사 묶음, 기존 40개 선정 이력, 별도 검색 도구 없음. 원문 확인 없이 RSS 제목만 판단하므로 완전한 사실검증은 아님.
- 월 자체 보수적 예약 한도 $2.00 (KST), 출력 최대 1800토큰. API 실패 시 5분 대기 및 다음 회차 재검토. 동일 ID 탈락·선정 재호출 방지.
- 비용 한도는 저장소 상태 커밋에 의존하는 내부 추정 제한이다. 커밋 실패/가격 변화/다른 API 호출/환율·세금까지 보장하지 않는다. 전용 API 프로젝트와 낮은 예산 알림 권장.
- 기존 HTML/CSS 디자인, 표시 40초, 송출 간격 및 기록 암호화 유지. 긴급 경계경보는 별도 기존 검증 로직 유지.
- 배포 전 전체 테스트 및 실제 방송/오프라인/인증 오류/사용량 확인 필요.

- 중대재해·위급재난: 국내 4개 언론사 재난 검색 경로 추가, GPT가 긴급성·신규성 판단. 30분 유효기간과 우선순위 110으로 일반 정치 자막보다 먼저 표시(기존 자막 종료 후). 기존 경계경보 검증 별도 유지. 공식 재난문자 API 직접 연동은 아직 아님.

- 이중 확인: Worker의 매분 방송 조회 외에도 GitHub는 수집 시작 직전과 OpenAI HTTP 요청 직전에 인증된 /live-status를 다시 조회. 오류/종료/미배포 시 차단. VIEW_PASSPHRASE와 기존 CAPTION_LOG_SECRET이 같아야 함. 방송 종료 직전 이미 시작된 요청의 사용량까지 취소할 수는 없음.
