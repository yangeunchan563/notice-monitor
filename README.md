# 위탁운용 공고 모니터

- `collect.py` : 수집 스크립트 (나라장터 API + 기관 게시판 첫 페이지)
- `index.html` : 공고 목록 화면 (GitHub Pages)
- `data/notices.json` : 수집 결과 (자동 갱신)
- `.github/workflows/collect.yml` : 매일 8회 자동 실행

## 설정
1. Settings → Secrets and variables → Actions → New repository secret
   - Name: `G2B_KEY` / Value: 공공데이터포털 일반 인증키(Decoding)
2. Settings → Pages → Source: Deploy from a branch → `main` / `(root)`
3. Actions 탭 → collect → Run workflow (첫 실행, 나라장터는 최근 14일치 수집)

## 수정
- 키워드: `collect.py` 의 `KEYWORDS`, `G2B_QUERIES`
- 수집 대상: `collect.py` 의 `SOURCES`
- 나라장터 주소: `G2B_BASE`, `G2B_PRE_BASE` (공공데이터포털 상세화면의 End Point와 다르면 수정)
- 사전규격 수집에는 공공데이터포털에서 "조달청_나라장터 사전규격정보서비스" 활용신청이 별도로 필요 (인증키는 같음)
