# Fly.io로 공개하기

STAR WARS를 누구나 볼 수 있게 공개하는 방법입니다. **Fly.io의 서버 한 대**가 모든 일을 맡습니다.

- **대시보드:** 방문자는 논문·테크 목록과 정리본만 보고, 관리자는 로그인해서 설정하고 실행합니다.
- **정기 실행:** 앱 안의 스케줄러가 30분마다 실행 간격이 지났는지 확인하고, 지났으면 돌립니다.
- **실행:** 논문 수집, PDF 정독, 평가와 리뷰 작성, Chromium으로 카드뉴스 렌더링, 영상 만들기까지 서버 안에서 합니다.

데이터는 **Supabase**(Postgres와 이미지 저장소)에 둡니다. 서버를 다시 배포하거나 옮겨도 데이터가 그대로 남습니다.

```mermaid
flowchart LR
    V[방문자] --> F
    A[관리자] --> F
    subgraph F[Fly.io 서버 한 대]
      W[대시보드] --- S[스케줄러] --- R[실행: 정독 · 리뷰 · 카드뉴스]
    end
    F --> DB[(Supabase Postgres)]
    F --> ST[(Supabase Storage)]
```

> [!NOTE]
> 서버는 항상 켜 둡니다(`fly.toml`의 `auto_stop_machines = "off"`). 꺼져 있으면 정기 실행이 돌지 않습니다. Chromium과 PDF 정독 때문에 메모리는 1GB로 잡아 두었습니다.

## 1. Supabase 준비

1. [supabase.com](https://supabase.com)에서 새 프로젝트를 만듭니다. 지역은 서버와 가까운 곳(예: Northeast Asia)을 고르세요.
2. **연결 문자열:** 프로젝트 화면 위쪽 **Connect**에서 **Session pooler** URI를 복사하고 `[YOUR-PASSWORD]`를 데이터베이스 비밀번호로 바꿉니다. 이것이 `DATABASE_URL`입니다. 테이블은 첫 배포 때 자동으로 만들어집니다.
   - 비밀번호를 넣을 때 `[ ]` 괄호까지 지우세요. 괄호가 남거나 비밀번호에 `@`·`#` 같은 문자가 있어도 앱이 알아서 고쳐 읽지만, 비밀번호는 영문·숫자로만 정하는 편이 가장 안전합니다.
   - `db.<프로젝트>.supabase.co`(Direct connection)도 Fly.io에서 쓸 수 있지만, IPv4로도 되는 Session pooler를 권장합니다.
   ```
   postgresql://postgres.<프로젝트>:<비밀번호>@aws-0-<지역>.pooler.supabase.com:5432/postgres
   ```
3. **Storage 키:** **Project Settings → API**에서 Project URL(`SUPABASE_URL`)과 `service_role` 키(`SUPABASE_SERVICE_ROLE_KEY`)를 복사합니다. 이미지 버킷(`starwars`)은 첫 업로드 때 **비공개**로 자동으로 만들어집니다. `service_role` 키는 서버에만 넣고 절대 공개하지 마세요.

> Supabase 없이 Fly 볼륨 하나에 SQLite와 이미지를 둘 수도 있습니다. 이 경우 `fly.toml` 맨 아래 주석의 `[mounts]`를 켜고 볼륨을 만들면 됩니다. 다만 서버를 늘리거나 옮기기 어려우니 Supabase를 권장합니다.

## 2. Fly.io 앱 만들기

1. [flyctl](https://fly.io/docs/flyctl/install/)을 설치하고 로그인합니다.
   ```bash
   fly auth login
   ```
2. 저장소 폴더에서 앱을 만듭니다. 이미 들어 있는 `fly.toml`과 `Dockerfile`을 그대로 씁니다.
   ```bash
   fly launch --no-deploy --copy-config --name <앱 이름>
   ```
   `fly.toml`의 `app =`이 그 이름으로 바뀝니다. 지역(`primary_region`)은 도쿄(`nrt`)가 기본이고, `fly platform regions`로 다른 곳을 볼 수 있습니다.

## 3. 비밀값 넣기

```bash
fly secrets set \
  ANTHROPIC_API_KEY=sk-ant-... \
  ADMIN_PASSWORD=관리자비밀번호 \
  SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))") \
  DATABASE_URL='postgresql://postgres.<프로젝트>:<비밀번호>@...pooler.supabase.com:5432/postgres' \
  SUPABASE_URL=https://<프로젝트>.supabase.co \
  SUPABASE_SERVICE_ROLE_KEY=eyJ... \
  OPENALEX_MAILTO=you@example.com
```

선택 항목도 같은 방법으로 넣습니다.

| 이름 | 쓰임 |
|---|---|
| `CARD_HANDLE` | 카드뉴스에 찍히는 계정 (기본 `@starwars.research`) |
| `SEMANTIC_SCHOLAR_API_KEY` | 인용 추적 |
| `GITHUB_TOKEN` | GitHub Trending을 못 읽을 때 쓰는 검색 API의 한도 늘리기 |
| `FIGMA_TOKEN`, `ADMIN_API_TOKEN` | 카드뉴스 Figma 편집 (아래 5단계) |

## 4. 배포

```bash
fly deploy
```

- **처음 배포:** Docker 이미지에 Python 패키지, Chromium, 한글·이모지 글꼴을 설치하므로 몇 분 걸립니다.
- **새 버전으로 바꾸기 전:** `python -m paperagent initdb`로 테이블과 새 컬럼을 준비합니다(`release_command`).
- **배포 직후 확인:**
  ```bash
  fly status          # 서버가 started 인지
  fly logs            # "scheduler started: checks every 30 min" 이 보이면 정기 실행 준비 완료
  fly open            # 브라우저로 열기
  ```
  `https://<앱 이름>.fly.dev`에 목록 화면이 나오면 성공입니다. `/login`에서 관리자로 로그인하면 트렌드·대기열·설정이 보이고, **지금 한 번 실행**을 누르면 바로 그 서버에서 돌기 시작합니다.

이후 코드를 고쳤을 때는 `fly deploy`만 다시 하면 됩니다([사용 설명서 5장](USAGE.md#5-flyio에-변경-사항-올리기)). 배포 때문에 서버가 재시작되면, 돌던 실행은 새 서버가 켜질 때 "중단"으로 정리되고 읽던 논문은 대기열로 돌아갑니다.

## 5. 카드뉴스를 Figma에서 고치기 (선택)

1. **Claude Code에 Figma 연결:** 저장소의 `.mcp.json`에 Figma MCP 원격 서버가 들어 있습니다. Claude Code에서 `/mcp`로 Figma에 로그인합니다. Starter 플랜(View seat)은 Figma MCP 호출이 한 달 20회로 제한되고, 카드 보내기 한 번에 1회가 쓰입니다. 시연이나 잦은 편집에는 유료 플랜의 Full 또는 Dev seat가 필요합니다.
2. **토큰:** 서버와 내 컴퓨터에 같은 토큰을 넣습니다. 저장소 폴더에서 아래를 한 번 실행하면 둘 다 들어가고, 토큰은 화면에 나오지 않습니다.
   ```bash
   TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
   fly secrets set ADMIN_API_TOKEN="$TOKEN"
   printf '\nSTARWARS_URL=https://<앱 이름>.fly.dev\nSTARWARS_ADMIN_TOKEN=%s\n' "$TOKEN" >> .env
   unset TOKEN
   ```
   `.env`는 git에 올라가지 않습니다. Claude Code는 `scripts/starwars_cards.py`로 이 값을 매번 읽으므로 **다시 시작할 필요가 없습니다.** `python3 scripts/starwars_cards.py check`로 연결을 확인할 수 있습니다.
   `FIGMA_TOKEN`(Figma **Settings → Security → Personal access tokens**, `file_content:read`)은 서버에만 넣습니다: `fly secrets set FIGMA_TOKEN=...`
3. **Figma로 보내기:** Claude Code에서 `/card-news-figma paper 12`처럼 실행하면 카드가 새 Figma 파일의 프레임(card_01 …)으로 만들어지고, 바로 편집할 수 있는 Figma 링크가 나옵니다. `.env`에 `STARWARS_URL`이 없으면 `fly.toml`의 앱 이름으로 주소를 정합니다.
4. **가져오기:** Figma에서 고친 뒤, 논문 페이지의 **카드 직접 편집 → Figma에서 가져오기**에 파일 주소를 넣습니다. 원래 카드는 보관되어 **원래 카드로 되돌리기**로 복구할 수 있습니다.

## 알아 둘 점

- **비용:** Fly.io는 쓴 만큼 냅니다. 1GB 서버 한 대를 항상 켜 두는 비용이 기본이고, 정확한 금액은 [Fly.io 요금표](https://fly.io/docs/about/pricing/)에서 확인하세요. Supabase는 무료 플랜으로 시작할 수 있습니다. 실제 비용의 대부분은 Claude API 사용료입니다.
- **메모리가 부족할 때:** 실행 중 서버가 재시작되거나 로그에 메모리 부족이 보이면 `fly scale memory 2048`로 2GB로 올리세요.
- **서버는 한 대로:** 스케줄러가 서버마다 하나씩 돌기 때문에 서버를 여러 대로 늘리지 마세요(`fly scale count 1`).
- **PDF 올리기:** 대시보드에서 PDF를 파일당 60MB까지 올릴 수 있습니다.
