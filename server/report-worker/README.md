# 오인식 제보 받는 곳 (Cloudflare Worker + KV)

확인 창(exe·웹)의 **[오인식 제보하기]** 가 보낸 제보(문제 그림, AI 영역, 인식 결과, 사용자 설명)를 저장하고,
`/admin` 페이지에서 보고 상태(새 제보 → 확인 중 → 고침/고치지 않음)와 메모를 남긴다.

- 프로그램에는 비밀 키가 없다. 관리 토큰(`ADMIN_TOKEN`)은 Worker 비밀 값으로만 있다.
- 막는 장치: 크기 4MB·PNG·형식 검사, 같은 IP 하루 30건, 전체 하루 400건(`wrangler.toml` 에서 바꿈),
  웹은 `ALLOWED_ORIGINS` 주소에서만. IP 는 저장하지 않고 날마다 바뀌는 해시 16자만 둔다.
- 무료 한도(KV): 하루 쓰기 1,000번(제보 한 건 = 2번), 저장 1GB(제보 한 건 보통 0.1~0.5MB).
  고친 제보는 지우거나 `fetch_reports.py` 로 내려받은 뒤 지우면 공간이 돌아온다.

## 처음 배포 (한 번)

```
cd server/report-worker
npx wrangler login                          # 브라우저에서 Cloudflare 로그인
npx wrangler kv namespace create REPORTS     # 나온 id 를 wrangler.toml 의 id 에
npx wrangler secret put ADMIN_TOKEN          # 긴 무작위 글 (관리 페이지 비밀번호)
npx wrangler deploy                          # https://hwp-math-report.<계정>.workers.dev
```

배포 주소(지금 https://hwp-math-report.hwp-math.workers.dev) + `/report` 를 `app/report.py` 의 `REPORT_URL` 에 넣고 exe·웹을 다시 만든다.

## 보기

- 브라우저: `https://hwp-math-report.<계정>.workers.dev/admin` → 관리 토큰 입력
- 내려받기: `python fetch_reports.py https://hwp-math-report.<계정>.workers.dev 받을폴더 --status new`

## 시험

```
npx wrangler dev --local      # http://localhost:8787 (ADMIN_TOKEN 은 .dev.vars 에)
node test.mjs http://localhost:8787 <토큰>
```
