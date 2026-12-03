# Vercel + Supabase로 공개하기

STAR WARS를 누구나 볼 수 있게 공개하는 방법입니다. 역할을 세 곳에 나눕니다.

| 곳 | 하는 일 |
|---|---|
| **Vercel** | 대시보드. 방문자는 논문·테크 목록과 정리본만 봅니다. 관리자는 로그인해서 설정하고 실행을 요청합니다. |
| **Supabase** | 데이터베이스(Postgres)와 카드 이미지·영상·그림 저장소(Storage). |
| **GitHub Actions** | 작업 서버. 논문 수집, PDF 정독, 카드뉴스 렌더링처럼 오래 걸리는 일을 합니다. 매시간 돌고, 관리자가 실행 버튼을 누르면 바로 시작합니다. |

> [!NOTE]
> Vercel 함수는 응답을 보내면 끝나고(최대 60초), Chromium·ffmpeg를 실을 수 없습니다. 그래서 Vercel의 대시보드는 실행 요청을 `jobs` 테이블에 넣기만 하고, GitHub Actions의 작업 서버가 그 요청을 처리합니다. 두 곳은 같은 Supabase 데이터베이스를 봅니다.

```mermaid
flowchart LR
    V[방문자] --> D[Vercel 대시보드]
    A[관리자] -->|실행·다시 만들기| D
    D -->|jobs에 요청| DB[(Supabase Postgres)]
    D -->|workflow_dispatch| W[GitHub Actions 작업 서버]
    W -->|요청 처리, 매시간 정기 실행| DB
    W -->|카드 이미지·영상| S[(Supabase Storage)]
    D -->|이미지 보여 주기| S
```

## 1. Supabase

1. [supabase.com](https://supabase.com)에서 새 프로젝트를 만듭니다. 지역은 Seoul(ap-northeast-2)을 권장합니다.
2. **연결 문자열:** 프로젝트 화면 위쪽 **Connect**에서 **Transaction pooler**(포트 `6543`)의 URI를 복사하고 `[YOUR-PASSWORD]`를 데이터베이스 비밀번호로 바꿉니다. 이것이 `DATABASE_URL`입니다.
   ```
   postgresql://postgres.<프로젝트>:<비밀번호>@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres
   ```
   테이블은 처음 접속할 때 자동으로 만들어집니다.
3. **Storage 키:** **Project Settings → API**에서 Project URL(`SUPABASE_URL`)과 `service_role` 키(`SUPABASE_SERVICE_ROLE_KEY`)를 복사합니다. 버킷(`starwars`)은 첫 업로드 때 **비공개**로 자동으로 만들어집니다. `service_role` 키는 서버에만 넣고 절대 공개하지 마세요.

## 2. GitHub Actions 작업 서버

워크플로 파일은 `.github/workflows/worker.yml`에 있습니다. 정기 실행과 수동 시작은 **기본 브랜치(main)에 있는 워크플로**만 동작하므로, 이 파일을 main에 병합해 두세요.

1. 저장소 **Settings → Secrets and variables → Actions → Secrets**에 넣습니다.

   | 이름 | 값 |
   |---|---|
   | `DATABASE_URL` | 1단계의 연결 문자열 |
   | `SUPABASE_URL` | 1단계의 Project URL |
   | `SUPABASE_SERVICE_ROLE_KEY` | 1단계의 service_role 키 |
   | `ANTHROPIC_API_KEY` | Claude API 키 |
   | `SEMANTIC_SCHOLAR_API_KEY` | (선택) 인용 추적 |

2. 같은 화면의 **Variables**에는 공개해도 되는 값을 넣습니다: `OPENALEX_MAILTO`(본인 이메일), `CARD_HANDLE`.
3. **Actions** 탭에서 `worker` 워크플로를 한 번 **Run workflow**로 실행해 보세요. 로그 끝에 `{'jobs_done': ..., 'scheduled_run': ...}`가 나오면 정상입니다. 첫 실행은 Chromium 설치 때문에 3~5분 걸립니다.

> 공개 저장소의 GitHub Actions는 무료입니다. 비공개 저장소는 계정의 무료 분량(월 2,000분)을 씁니다.

## 3. Vercel

1. [vercel.com](https://vercel.com)에서 **Add New → Project**로 이 저장소를 가져옵니다. Framework Preset은 **Other**로 두면 됩니다. `vercel.json`이 모든 주소를 `api/index.py`(Flask 앱)로 보냅니다.
2. **Environment Variables**에 넣습니다.

   | 이름 | 값 |
   |---|---|
   | `DATABASE_URL` | 1단계의 연결 문자열 (Transaction pooler) |
   | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | 1단계의 값 |
   | `ADMIN_PASSWORD` | 관리자 비밀번호 (꼭 넣으세요) |
   | `SECRET_KEY` | 긴 임의 문자열: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
   | `ANTHROPIC_API_KEY` | Claude API 키 (설정 화면의 API 확인용) |
   | `GITHUB_DISPATCH_TOKEN` | (권장) 아래 4단계의 토큰 |
   | `GITHUB_REPO` | `SeonGyuJang/STAR_WARS` (다른 저장소면 그 이름) |
   | `FIGMA_TOKEN`, `ADMIN_API_TOKEN` | (선택) 카드 편집용, 아래 5단계 |

3. **Deploy**를 누릅니다. 배포 주소를 열어 목록 화면이 나오면 성공입니다. `/login`에서 관리자로 로그인하면 트렌드·대기열·설정이 보입니다.

Vercel은 `requirements.txt`(대시보드에 필요한 가벼운 패키지)만 설치합니다. PDF·Chromium·영상용 패키지는 `requirements-worker.txt`에 있고 작업 서버에서만 설치합니다.

## 4. 실행 버튼으로 작업 서버 바로 시작하기 (권장)

토큰이 없으면 관리자가 누른 실행은 대기열에 들어가 다음 정기 실행(매시간 17분) 때 처리됩니다. 바로 시작하려면:

1. GitHub **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**
2. Repository access: 이 저장소만, Permissions: **Actions: Read and write**
3. 만든 토큰을 Vercel의 `GITHUB_DISPATCH_TOKEN`에 넣고 다시 배포합니다.

이제 **지금 실행**, **지금 읽기**, **카드 다시 만들기** 등을 누르면 1~3분 안에 작업 서버가 시작되고, 진행 상황은 실행 콘솔과 **설정 → 작업 서버**에서 보입니다.

## 5. 카드뉴스를 Figma에서 고치기 (선택)

1. **Claude Code에 Figma 연결:** 이 저장소의 `.mcp.json`에 Figma MCP 원격 서버가 들어 있습니다. Claude Code에서 `/mcp`로 Figma에 로그인합니다. Figma 파일에 쓰려면 Full seat가 필요합니다.
2. **토큰:** Vercel에 `ADMIN_API_TOKEN`(긴 임의 문자열)을 넣고, Claude Code를 실행하는 터미널에 같은 값을 `STARWARS_ADMIN_TOKEN`으로, 대시보드 주소를 `STARWARS_URL`로 둡니다.
3. **Figma로 보내기:** Claude Code에서 `/card-news-figma paper 12`처럼 실행하면 카드가 Figma 프레임(card_01 …)으로 만들어집니다.
4. **가져오기:** Figma에서 고친 뒤, 논문 페이지의 **카드 직접 편집 → Figma에서 가져오기**에 파일 주소를 넣습니다. 이 버튼은 Vercel의 `FIGMA_TOKEN`(Figma **Settings → Security → Personal access tokens**, `file_content:read`)으로 프레임을 PNG로 내보내 카드를 바꿉니다. 원래 카드는 보관되어 **원래 카드로 되돌리기**로 복구할 수 있습니다.

## 알아 둘 점

- **PDF 올리기:** Vercel은 요청 크기를 4.5MB로 제한하므로, 대시보드에서 올리는 PDF는 한 번에 약 4MB까지입니다. 더 큰 논문은 arXiv 링크로 추가하거나 로컬에서 올리세요.
- **실행 중 표시:** 작업 서버가 같은 데이터베이스에 진행 상황을 쓰므로, 실행 콘솔과 강제 종료는 Vercel에서도 그대로 동작합니다.
- **이미지 전달:** 카드 이미지는 대시보드가 Supabase에서 읽어 보여 주고, 영상과 ZIP은 1시간짜리 서명 링크로 Supabase에서 바로 내려받게 합니다.
- **비용:** Vercel Hobby, Supabase Free, 공개 저장소의 GitHub Actions로 시작할 수 있습니다. 실제 비용은 Claude API 사용료가 대부분입니다.
