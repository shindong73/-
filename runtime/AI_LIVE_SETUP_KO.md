# PRISM AI 속보 전환
- GitHub Secret: OPENAI_API_KEY. Cloudflare Secrets: YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN, 기존 GITHUB_DISPATCH_TOKEN.
- Google OAuth 앱은 장기 운영용 게시 상태여야 함. 테스트 상태의 갱신 토큰은 7일 만료 가능.
- main 반영 후 Cloudflare Worker의 minute-dispatch.mjs도 별도로 배포해야 한다. GitHub 푸시만으로 Worker가 자동 배포되지 않는다.
- Worker가 인증된 채널의 liveBroadcasts active 목록에서 실제 live를 확인한 경우에만 ai_live 워크플로를 요청한다. OAuth 오류 시 수집하지 않는다.
- 기존 5분 GitHub 스케줄과 과거 Worker의 live 요청은 AI 수집하지 않도록 변경. 수동/테스트는 계속 사용 가능.
- gpt-6-luna Responses API, 10개 신규 기사 묶음, 기존 40개 선정 이력, 별도 검색 도구 없음. 원문 확인 없이 RSS 제목만 판단하므로 완전한 사실검증은 아님.
- 월 자체 보수적 예약 한도 $2.00 (KST), 출력 최대 1800토큰. API 실패 시 5분 대기 및 다음 회차 재검토. 동일 ID 탈락·선정 재호출 방지.
- API 호출 전 main에 보수적 토큰 비용을 예약한다. 예약 푸시에 실패하면 호출을 시작하지 않으며, 호출 후 워크플로가 중단되어도 이미 저장된 예약액은 유지된다. $2는 이 워크플로의 내부 한도다. 실제 청구액은 토큰 사용량, 결제 환율, 세금과 같은 프로젝트의 다른 API 사용량에 따라 달라진다.
- 기존 HTML/CSS 디자인, 표시 40초, 송출 간격 및 기록 암호화 유지. 긴급 경계경보는 별도 기존 검증 로직 유지.
- 배포 전 전체 테스트 및 실제 방송/오프라인/인증 오류/사용량 확인 필요.

- 중대재해·위급재난: 국내 4개 언론사 재난 검색 경로 추가, GPT가 긴급성·신규성 판단. 30분 유효기간과 우선순위 110으로 일반 정치 자막보다 먼저 표시(기존 자막 종료 후). 기존 경계경보 검증 별도 유지. 공식 재난문자 API 직접 연동은 아직 아님.

- Worker가 매분 방송을 조회하고, GitHub 수집기는 최대 8개 RSS 요청으로 구성된 각 묶음 직전과 OpenAI HTTP 요청 직전에 인증된 `/live-status`를 조회한다. 묶음 사이에 종료 또는 오류를 감지하면 남은 수집을 시작하지 않고 OpenAI도 호출하지 않는다. RSS 재시도는 다음 분의 방송 확인 뒤에 진행한다. `VIEW_PASSPHRASE`와 기존 `CAPTION_LOG_SECRET`은 같은 값을 사용한다. 이미 진행 중인 외부 요청은 계속 완료될 수 있다.
- GPT 승인을 받은 기사도 기존 원문 및 자막 이력으로 중복 검사를 거친다. 원문을 그대로 사용하거나 근거 없이 피해 규모·대피 명령·경계경보를 추가한 자막은 제외한다. 사실 판단에 사용하는 기사 자료는 확인된 RSS 제목이다.
