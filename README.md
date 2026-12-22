# 📈 stock-data-pipeline — 무료 소스 기반 주식 분석 자료 파이프라인

유료 FMP 없이 **무료 공개 데이터 소스만으로** 종목별 분석 자료를 모아 ZIP 으로 묶고,
Google Drive 섹터별 폴더에 자동 정리(최신 ZIP 1개만 유지)하며, 원하면 클로드·LLM 이 읽기 좋은
정적 **WIKI 페이지**(`index.json` + 종목별 마크다운/HTML)까지 만들어 주는 GitHub Actions 파이프라인입니다.

```
[티커 입력] ──► [GitHub Actions 수동 실행 (workflow_dispatch)]
                   │
                   ├─ 미국: yfinance · SEC EDGAR(10-K/10-Q/20-F + Risk Factors) · FMP(선택)
                   └─ 한국: OpenDART · FinanceDataReader/pykrx(→네이버 폴백) · 관세청 수출입(선택)
                   │
                   ├─ 최소 데이터 검증 (껍데기 ZIP 차단)
                   ├─ 종목별 ZIP 생성 → Artifacts 저장
                   ├─ Google Drive 섹터 폴더 업로드 → 크기·MD5 검증 → 같은 티커 구버전 .zip 만 휴지통 이동
                   └─ (선택) 정적 WIKI: index.json + tickers/{TICKER}.md / .html → Artifacts 저장
```

> ⚠️ 이 저장소에는 API 키·이메일·전화번호·결제정보·개인 Google Drive 폴더 ID 등
> **어떤 민감정보도 포함하지 않습니다.** 모든 값은 GitHub Secrets 에서만 읽습니다.
> 저장소는 Public 이므로 민감정보를 코드·README·커밋에 절대 적지 마세요.

---

## 1. 빠른 시작

1. 이 저장소를 연동된 GitHub 계정 아래 **Public** 저장소로 만든 뒤 아래 [GitHub Secrets](#2-github-secrets-등록)를 등록합니다.
2. GitHub → **Actions** → **📈 Stock Data Pipeline** → **Run workflow** 를 누르고 입력값을 채웁니다.
   - `tickers`: `AAPL,MSFT,NVDA` (미국 2~3개) 또는 `005930,000660,042700` (한국 2~3개)
   - `sector`: `반도체` / `전력·신재생` / `방산` / `바이오` / `우라늄`
   - `market`: `auto`(기본) — 6자리 숫자·`.KS`·`.KQ` 는 한국, 나머지는 미국으로 자동 판별
   - `build_wiki`: `true` 면 정적 WIKI 페이지도 생성 (기본 `false`)
3. 실행이 끝나면 **Artifacts** 에 `stock-data-zips-{run번호}` 가 남고, Drive 시크릿이 있으면
   Drive 의 `주식자료/{sector}/` 에 ZIP 이 업로드되며 같은 티커의 구버전 ZIP 만 휴지통으로 이동합니다.
4. 실행 요약(수집 성공/빈 항목 비율, 검증 제외 사유, 빈 항목 목록, Drive 업로드 결과)은
   Actions 실행 화면의 **Job Summary** 와 Artifacts 의 `summary.md` / `summary.json` 에서 확인합니다.

### 한 번에 몇 종목씩?

- **미국 2~3종목** 또는 **한국 2~3종목** 단위로 나눠 실행하세요. (워크플로우 `timeout-minutes: 30`)
- 한 번의 실행은 순차적으로 1개씩만 돌아갑니다 (`concurrency: cancel-in-progress: false`). 연달아 눌러도 큐에 쌓여 순서대로 실행됩니다.
- `workflow_dispatch` 수동 실행 전용이며 **cron 예약 실행은 없습니다.**
- 무료 API 한도(FMP 하루 250콜, SEC 초당 10건, DART·관세청 일일 한도)를 감안한 규모입니다.

---

## 2. GitHub Secrets 등록

저장소 → **Settings → Secrets and variables → Actions → New repository secret**

| Secret 이름 | 필수 여부 | 설명 |
| --- | --- | --- |
| `SEC_CONTACT_EMAIL` | 미국 종목 필수 | SEC EDGAR 요청 `User-Agent` 에 들어갈 본인 이메일. 없으면 403 이 나므로 **미국 공시 수집을 건너뜁니다**(나머지는 정상). 값은 코드가 아니라 Secret 에만 저장됩니다. |
| `DART_API_KEY` | 한국 종목 필수 | 금융감독원 OpenDART 무료 API 키 (opendart.fss.or.kr). 없으면 한국 공시·재무 수집을 건너뜁니다. |
| `TRADE_API_KEY` | 선택 | 공공데이터포털 관세청 HS 품목별 수출입실적 API 키. 없으면 건너뜁니다. (`config/hs_codes.json` 에 HS 코드 매핑이 있는 종목만 사용) |
| `FMP_API_KEY` | 선택 | Financial Modeling Prep 무료 티어 키(하루 250콜). 없어도 정상 동작합니다. |
| `GDRIVE_ROOT_FOLDER_ID` | Drive 업로드 시 | Drive 루트 폴더 `주식자료` 의 폴더 ID. Public 저장소에 적지 말고 Secret 으로만 등록하세요. |
| `GDRIVE_OAUTH_TOKEN_JSON` | Drive 업로드 시 (권장) | 본인 Google 계정 OAuth 자격증명 JSON **전체 문자열**. 개인 드라이브에 바로 업로드할 수 있어 가장 간단합니다. |
| `GDRIVE_SERVICE_ACCOUNT_JSON` | Drive 업로드 시 (대안) | 서비스 계정 키 JSON 전체. 이 경우 서비스 계정 이메일을 `주식자료` 폴더에 **편집자**로 공유해야 합니다. |

- 기존에 다른 저장소에서 쓰던 `DART_API_KEY`, `TRADE_API_KEY` **값이 있으면 그대로 복사해 등록**하면 됩니다.
- Google Drive 관련 시크릿 3개(`GDRIVE_ROOT_FOLDER_ID` + `GDRIVE_OAUTH_TOKEN_JSON` 또는 `GDRIVE_SERVICE_ACCOUNT_JSON`) 중 하나라도 없으면
  **업로드 단계만 건너뛰고 Artifacts 저장 단계는 정상 성공**합니다.
- `GDRIVE_OAUTH_TOKEN_JSON` 을 쓸 경우, 접근 토큰이 만료돼 있어도 `refresh_token` 으로 자동 갱신합니다.

### 2-1. Google Drive 인증 준비 (선택)

**방법 A — OAuth 사용자 자격증명 (권장, 개인 드라이브)**

1. Google Cloud Console 에서 프로젝트를 만들고 **Google Drive API** 를 사용 설정합니다.
2. OAuth 동의 화면(외부, 테스트 사용자에 본인 계정 추가) → OAuth 클라이언트 ID(데스크톱 앱)를 만듭니다.
3. Drive 권한(`https://www.googleapis.com/auth/drive`)으로 refresh token 을 받아 아래 형식의 JSON 을 만듭니다.
   실제 값은 GitHub Secret `GDRIVE_OAUTH_TOKEN_JSON` 에만 넣습니다.

   ```json
   {
     "token": "",
     "refresh_token": "REFRESH_TOKEN_VALUE",
     "token_uri": "https://oauth2.googleapis.com/token",
     "client_id": "CLIENT_ID.apps.googleusercontent.com",
     "client_secret": "CLIENT_SECRET",
     "scopes": ["https://www.googleapis.com/auth/drive"]
   }
   ```

**방법 B — 서비스 계정**

1. Google Cloud 프로젝트에서 서비스 계정을 만들고 키 JSON 을 내려받습니다.
2. 서비스 계정 이메일(`...@....iam.gserviceaccount.com`)을 Drive `주식자료` 폴더에 **편집자**로 공유합니다.
3. JSON 전체를 GitHub Secret `GDRIVE_SERVICE_ACCOUNT_JSON` 에 넣습니다.

### 2-2. Google Drive 폴더 구조

```
주식자료/                  ← GDRIVE_ROOT_FOLDER_ID 가 가리키는 루트 폴더
├── 반도체/
├── 전력·신재생/
├── 방산/
├── 바이오/
└── 우라늄/
```

- 파이프라인은 `GDRIVE_ROOT_FOLDER_ID` 아래에서 섹터 폴더를 **이름으로 먼저 찾고, 없을 때만** 생성합니다(중복 생성 방지).
- 섹터 폴더 이름은 워크플로우 선택지와 정확히 같아야 합니다: `반도체`, `전력·신재생`, `방산`, `바이오`, `우라늄`.

---

## 3. 데이터 소스 (FMP 유료 대체 무료 조합)

| 시장 | 용도 | 소스 | 항목 |
| --- | --- | --- | --- |
| 미국 | 재무·시세·배당·밸류 | `yfinance` | 프로필, 밸류에이션, 5년 일봉, 수익률·변동성·52주, 손익/재무상태/현금흐름(연간·분기), 배당, 분할 |
| 미국 | 공시 원문·Risk Factor | SEC EDGAR 공식 무료 API (`data.sec.gov`) | 기업 메타데이터(CIK·SIC), 최근 공시, 연차보고서(10-K 또는 20-F) 원문, 분기보고서(10-Q 또는 FPI 6-K) 원문, Risk Factors 섹션 |
| 미국 | 보조(선택) | FMP 무료 티어 | 프로필, 시세 스냅샷, TTM 재무비율 (하루 250콜 제한) |
| 한국 | 공시·재무 | 금융감독원 OpenDART 무료 API | 기업코드 매핑, 사업보고서 재무제표, 최근 분기·반기 재무제표, 최근 1년 공시 목록 |
| 한국 | 시세·수급 | `FinanceDataReader` → `pykrx` → **네이버 금융 폴백** | 5년 일봉, 현재 시세·밸류(네이버), 외국인·기관 순매매(수급) |
| 한국 | 수출입(선택) | 공공데이터포털 관세청 HS 품목별 수출입실적 | HS 코드별 월별 수출 실적 (15초 타임아웃, 예외 시 빈 항목 처리) |

### 수집 항목 key 목록

**미국 (20개 항목)**

| 구분 | item key |
| --- | --- |
| yfinance (12) | `yf_profile`, `yf_valuation`, `yf_price_history`, `yf_price_summary`, `yf_income_annual`, `yf_income_quarterly`, `yf_balance_annual`, `yf_balance_quarterly`, `yf_cashflow_annual`, `yf_cashflow_quarterly`, `yf_dividends`, `yf_splits` |
| SEC EDGAR (5) | `sec_company`, `sec_recent_filings`, `sec_annual_report`, `sec_quarterly_report`, `sec_risk_factors` |
| FMP 선택 (3) | `fmp_profile`, `fmp_quote`, `fmp_ratios` |

**한국 (8개 항목)**

| 구분 | item key |
| --- | --- |
| OpenDART (4) | `dart_company`, `dart_financials_annual`, `dart_financials_quarterly`, `dart_disclosures` |
| 시세·수급 (3) | `kr_price_history`, `kr_quote`, `kr_investor_flows` |
| 관세청 선택 (1) | `kr_trade_exports` |

각 항목은 `ok`(성공) / `empty`(빈 항목) / `skipped`(건너뜀: 선택 항목·키 미설정·FPI 10-Q 해당 없음) 중 하나로 기록됩니다.

---

## 4. ZIP 산출물 구조

`dist/zips/{TICKER}_{YYYYMMDD}-{HHMM}.zip` — 종목 1개당 ZIP 1개 (KST 기준 시각)

```
{TICKER}_{YYYYMMDD}-{HHMM}.zip
├── report.md                 ← 사람·클로드가 먼저 읽는 한국어 리포트
├── manifest.json             ← 수집 항목 결과·검증 결과·메타데이터
├── facts.json                ← 리포트 생성용 핵심 수치
├── prices/
│   ├── us_{TICKER}_5y.csv    (미국) / kr_{CODE}_5y.csv (한국)
├── us/                       (미국)
│   ├── yf_info.json, yf_valuation.json, price_summary.json
│   ├── fin_income_annual.csv, fin_income_quarterly.csv
│   ├── fin_balance_annual.csv, fin_balance_quarterly.csv
│   ├── fin_cashflow_annual.csv, fin_cashflow_quarterly.csv
│   ├── dividends.csv, splits.csv
│   └── fmp_*.json            (FMP_API_KEY 설정 시)
├── sec/                      (미국, SEC_CONTACT_EMAIL 설정 시)
│   ├── company.json, submissions.json, recent_filings.json, annual_meta.json
│   ├── annual/{FORM}_{YYYY-MM-DD}.txt     ← 10-K / 20-F 원문 텍스트
│   ├── quarterly/{FORM}_{YYYY-MM-DD}.txt  ← 10-Q / FPI 6-K
│   └── risk_factors.txt                   ← Item 1A(10-K) / Item 3.D(20-F) 섹션
├── kr/                       (한국)
│   ├── dart_company.json, dart_financials_annual.json/.csv,
│   │   dart_financials_quarterly.json/.csv, dart_disclosures.json/.csv
│   ├── naver_quote.json
│   └── investor_flows.csv
└── trade/                    (한국, TRADE_API_KEY + HS 매핑 시)
    ├── trade_exports.json
    └── trade_exports.csv
```

---

## 5. 안정성 규칙과 예외 처리

### 5-1. 최소 데이터 검증 (껍데기 ZIP 차단)

상장폐지·오타 티커가 껍데기 ZIP 으로 남지 않도록 ZIP 생성·업로드 전에 검증합니다.

| 조건 | 미국(US) | 한국(KR) |
| --- | --- | --- |
| 가격 이력 행 수 | `yf_price_history` ≥ 20행 | `kr_price_history` ≥ 20행 |
| 성공 항목 수 | ≥ 4개 | ≥ 3개 |
| 핵심 재무/시세 | `yf_income_annual` / `yf_balance_annual` / `yf_cashflow_annual` 중 1개 이상 | `dart_financials_annual` / `dart_financials_quarterly` / `kr_quote` 중 1개 이상 |

검증 미달 티커는 **ZIP 을 만들지 않고 Drive 업로드에서도 제외**되며, 사유가 요약 로그에 남습니다.

### 5-2. 외국발행인(FPI) 20-F 예외 처리

캐나다 등 외국발행인은 10-K/10-Q 대신 **20-F**(연차)와 **6-K**(수시)를 제출합니다.

- 최근 공시에서 20-F/40-F 가 보이면 FPI 로 판별해 `sec_annual_report` 는 **20-F 원문을 정상 수집**합니다.
- `sec_quarterly_report` 는 FPI 인 경우 6-K 가 있으면 수집하고, 없으면 **`skipped`(정상)** 로 처리해 빈 항목 비율을 깎지 않습니다.
- 문서가 작아도 최소 크기 기준으로 실패 처리하지 않습니다.
- Risk Factors 는 20-F 의 **Item 3.D** 섹션에서 추출합니다 (10-K 는 Item 1A). 목차(Table of Contents)에 같은 제목이 먼저 나와도 가장 긴 본문 섹션을 고릅니다.

### 5-3. 빈 항목이 생겨도 배치가 죽지 않음

- 403·타임아웃·데이터 없음이 발생한 항목은 `empty` 로 기록하고 **다른 항목·다른 티커 수집은 계속**합니다.
- 에러 메시지에 섞일 수 있는 API 키(`crtfc_key`, `serviceKey`, `apikey` 등)는 저장 전에 자동 마스킹(`***`)합니다. 요청 URL 은 쿼리스트링을 제거한 주소만 남깁니다.
- 실행이 끝나면 **수집 성공/빈 항목 비율** 요약을 만듭니다. 예: `66/78 (84.6%)` (건너뜀은 분모에서 제외)
  - `dist/summary.json` — 전체/티커별 비율, 검증 결과, 빈 항목 목록, 경고, Drive 결과
  - `dist/summary.md` — 같은 내용의 Markdown 표
  - GitHub **Step Summary** 에도 자동 첨부

### 5-4. Google Drive 정리 규칙

1. 루트 폴더(`GDRIVE_ROOT_FOLDER_ID`) 아래 섹터 폴더를 이름으로 찾거나 생성합니다.
2. 새 ZIP 을 업로드합니다.
3. 업로드 결과의 **파일 크기와 MD5** 를 로컬 파일과 비교합니다. 하나라도 다르면 새 업로드를 되돌리고(휴지통) 기존 ZIP 은 **건드리지 않습니다**.
4. 검증이 통과한 뒤에만 같은 티커의 구버전 **`.zip` 파일만** 휴지통으로 이동합니다 (`trashed: true` — 30일 내 복구 가능).
   - 대상: 파일명이 `{TICKER}`, `{TICKER}_...`, `{TICKER}-...`, `{TICKER}....` 로 시작하는 `.zip` (섹터 폴더가 바뀐 경우도 포함해 루트 아래 전체에서 정리)
   - 제외: 다른 티커 ZIP(`MSFT_...zip`, `AAPL2_...zip`), HTML·PDF·MD·위키 문서, 폴더, 이미 휴지통인 파일
5. 위키 문서·HTML·PDF·MD 등 `.zip` 이 아닌 파일은 **어떤 경우에도 삭제하지 않습니다.**

### 5-5. 64MB 초과 파일 경고

ZIP 이 64MB 를 넘으면 로그·요약·리포트에 경고를 남깁니다.
Google Drive API 다운로드 제한(64MB)에 대비해 **① 분할 압축(`zip -s 32m`), ② Drive 공유 링크로 직접 받기, ③ Google Colab 드라이브 마운트 후 읽기** 방법을 함께 안내합니다.

---

## 6. 클로드용 정적 WIKI 활용 (선택)

워크플로우 입력 `build_wiki: true` 로 실행하면 `dist/wiki/` 가 만들어지고 Artifact `stock-wiki-site-{run번호}` 로 저장됩니다.

```
wiki/
├── index.json          ← 기계가 읽는 인덱스 (ticker, name, market, sector, updated_at, coverage, zip_filename, markdown, html, tags, metrics)
├── index.html          ← 브라우저용 목록 페이지
└── tickers/
    ├── {TICKER}.md     ← front matter + 전체 리포트 (클로드가 읽기 좋은 텍스트)
    └── {TICKER}.html   ← 같은 내용의 정적 HTML
```

- `index.json` 에는 검증을 통과한 종목만 들어가고, 제외된 종목은 `excluded` 배열에 사유와 함께 기록됩니다.
- 클로드 등 LLM 에는 `index.json` → `tickers/{TICKER}.md` 순서로 읽히면 됩니다.

### Cloudflare Workers Static Assets 로 배포하기 (무료)

1. Artifact 에서 `stock-wiki-site-{run번호}` 를 내려받아 압축을 풀어 `./wiki` 폴더로 둡니다.
2. Cloudflare 계정으로 로그인한 뒤 정적 자산으로 배포합니다.

   ```bash
   npm install -g wrangler
   wrangler login
   wrangler deploy --assets ./wiki --name stock-wiki
   ```

   또는 `wrangler.jsonc`:

   ```jsonc
   {
     "name": "stock-wiki",
     "compatibility_date": "2026-01-01",
     "assets": { "directory": "./wiki" }
   }
   ```

   ```bash
   wrangler deploy
   ```

- Workers 무료 플랜의 Static Assets 는 정적 요청이 무료이며, 페이지 수가 수십~수백 종목 수준이면 이 구성으로 충분합니다.
- **용량이 커지면 R2 로 전환**: 정적 HTML·JSON 수가 많아지거나 ZIP 원본도 함께 제공하고 싶다면
  `wrangler r2 bucket create stock-wiki` 로 버킷을 만들고, Worker 에서 R2 바인딩(`env.BUCKET.get(key)`)으로
  파일을 서빙하거나 `rclone`/`aws s3 sync --endpoint-url https://<account>.r2.cloudflarestorage.com` 로 업로드하세요.
  R2 는 저장 용량과 요청 수에 따라 과금되지만 무료 한도가 넉넉합니다.

---

## 7. 로컬 실행과 테스트

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# 파이프라인 1회 실행 (환경변수에 시크릿을 넣거나 비워 두면 건너뜀)
SEC_CONTACT_EMAIL="you@example.com" DART_API_KEY="..." \
  python -m src.main --tickers "AAPL,MSFT" --sector 반도체 --market US

# Google Drive 업로드 (환경변수: GDRIVE_ROOT_FOLDER_ID, GDRIVE_OAUTH_TOKEN_JSON 또는 GDRIVE_SERVICE_ACCOUNT_JSON)
python -m src.drive_sync --zips-dir dist/zips --sector 반도체 --summary dist/summary.json

# WIKI 생성
python -m src.wiki_builder --work-dir work --out-dir dist/wiki --sector 반도체 --summary dist/summary.json

# 테스트 (pytest 단위 테스트 — 외부 네트워크 없이 동작)
pytest -q
```

테스트 범위: ZIP 패키징·최소 데이터 검증(껍데기 ZIP 차단), FPI(20-F/6-K) 정상 처리·Risk Factors 추출,
수집 성공/빈 항목 비율 요약(66/78)과 Step Summary Markdown, 64MB 초과 경고, Drive 구버전 정리 대상 필터
(같은 티커 구버전 `.zip` 만, 다른 티커·HTML·PDF·MD 제외)와 검증 후 휴지통 흐름, WIKI `index.json` 생성.

---

## 8. 디렉토리 구성

```
.github/workflows/pipeline.yml   수동 실행 전용 워크플로우 (concurrency 순차, timeout 30분, Drive 조건부 업로드)
config/hs_codes.json             (선택) 관세청 API 용 종목코드 → HS 코드 매핑 참고표
src/
  main.py                        수집 → 검증 → ZIP → 요약 진입점
  config.py                      상수 (민감정보 없음)
  tickers.py                     티커 파싱·시장 판별
  http_utils.py                  타임아웃 적용 HTTP 헬퍼 (에러 메시지 키 마스킹)
  collectors/us_yfinance.py      미국 재무·시세·배당·밸류에이션
  collectors/us_sec.py           SEC EDGAR 공시 원문 + Risk Factors (FPI 20-F 처리)
  collectors/us_fmp.py           FMP 무료 티어 (선택)
  collectors/kr_dart.py          OpenDART 공시·재무
  collectors/kr_price.py         FinanceDataReader/pykrx → 네이버 폴백
  collectors/kr_trade.py         관세청 수출입 (선택, 타임아웃 예외처리)
  packaging.py                   최소 데이터 검증, ZIP 생성, 64MB 경고
  report.py                      티커별 report.md
  summary.py                     수집 비율 요약 (JSON/Markdown/Step Summary)
  drive_sync.py                  Drive 업로드·검증·구버전 ZIP 정리
  wiki_builder.py                정적 WIKI (index.json + md/html)
tests/                           pytest 단위 테스트
```

---

## 9. 보안 원칙 · 한계

- **민감정보는 GitHub Secrets 에만** 저장하고, 코드·README·이슈·커밋 메시지·Artifacts 어디에도 키/이메일/Drive ID 를 남기지 않습니다.
- 실행 로그의 에러 메시지에서 API 키로 보이는 쿼리 파라미터 값은 자동으로 `***` 처리합니다.
- 저장소가 Public 인 경우 **Actions Artifacts 와 로그도 공개**됩니다. ZIP 에는 공개 데이터(주가·재무·공시 원문)만 들어가며, Secret 값은 절대 포함되지 않습니다.
- 무료 데이터 소스는 지연·누락·스키마 변경이 있을 수 있습니다. 빈 항목은 리포트의 "데이터 한계·주의" 절에 그대로 표시하며, 투자 판단 전에는 원문 공시와 대조하세요.
- 이 저장소는 투자 조언을 제공하지 않습니다.
