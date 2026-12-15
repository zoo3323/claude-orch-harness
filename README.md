# claude-orch-harness

**Claude Code 지휘 세션 하나가 여러 서버에 작업 세션을 띄우고, 일하는 중에도 지시를 넣고, 검토를 받아 거두는 하네스.** 관제 웹 화면이 함께 온다.

![license MIT](https://img.shields.io/badge/license-MIT-2f86c0) ![python 3.10+](https://img.shields.io/badge/python-3.10%2B-3f9f64) ![stdlib only](https://img.shields.io/badge/의존성-표준%20라이브러리만-566273) ![Claude Code](https://img.shields.io/badge/Claude%20Code-CLI-7c4dbf)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/hero-dark.svg">
  <img alt="지휘 세션이 서버 세 대에 작업 세션을 띄우고 관제 화면에서 상태와 단계를 보는 구조" src="docs/media/hero-light.svg" width="100%">
</picture>

<p align="center">
  <img alt="orch spawn, ls, 일하는 중에 send, show, wait, rm 까지 터미널에서 돌린 모습" src="docs/media/terminal-demo.gif" width="100%">
</p>

> 위 터미널은 가짜 실행기(`tests/fake_claude`)로 실제 `orch` 명령을 돌린 출력이다. 그림과 화면 속 이름, 과제, 주소는 모두 지어낸 예시다.

*English summary.* A small harness for running many Claude Code sessions across your own machines. One interactive "conductor" session uses the `orch` CLI to spawn worker sessions over ssh, send follow-up instructions even while a worker is mid-turn (via `--input-format stream-json` with stdin kept open), run fresh-eyes review sessions with an automatic fix/re-review loop, let workers message each other, and archive results. A read-only web dashboard shows every server and session as a tree with stage dots and a "needs a human" banner. Python standard library only, nothing to build; the docs are in Korean.

---

## 무엇을 해 주는가

### 세션을 만들고, 단계를 보여 주고, 거둔다

`orch spawn` 이 지시서를 서버에 보내 `claude -p` 세션을 띄운다. 실행기가 도구 호출로 조사, 구현, 테스트, 검증 단계를 추정해 점으로 보여 준다. 끝나면 Stop 훅이 보고서와 `verify.sh` 를 확인하고, `orch review` 가 처음 보는 세션에게 검토를 맡기고(통과면 수용), `orch rm` 이 보관한 뒤 지운다.

<p align="center"><img src="docs/media/web-lifecycle.gif" alt="관제 화면에서 세션 둘이 생기고 조사, 구현, 테스트, 검증, 검토를 지나 수용되고 보관되는 모습" width="620"></p>

### 사람이 볼 차례를 맨 위에 띄운다

권한 거부, 세션의 질문, 막힘은 "사람이 볼 차례" 띠와 빨간 마디로 보인다. 지휘 세션이 `orch send` 로 답하면 풀린다.

<p align="center"><img src="docs/media/web-attention-light.png" alt="사람이 볼 차례 띠에 질문과 권한 거부가 뜬 관제 화면" width="620"></p>

### 세션끼리 말하게 한다

작업 세션은 `orch-msg <상대 id> "..."` 로 다른 서버의 세션에게 묻는다. `orch review --loop` 는 반려 보고서를 작성 세션에 보내 고치게 하고 같은 검토 세션이 다시 판정한다. 오른쪽 연결선이 그 쌍을 잇는다(보라 실선은 검토 왕복, 파랑 점선은 주고받기).

<p align="center"><img src="docs/media/web-messages-light.png" alt="작성 세션과 검토 세션의 검토 왕복, 다른 서버 세션끼리 주고받은 메시지가 연결선으로 보이는 관제 화면" width="620"></p>

---|---|
| <img src="docs/media/web-lifecycle.gif" alt="관제 화면에서 세션 둘이 생기고 조사, 구현, 테스트, 검증, 검토를 지나 수용되고 보관되는 모습" width="380"> | **세션을 만들고 거둔다.** `orch spawn` 이 지시서를 서버에 보내 `claude -p` 세션을 띄운다. 끝나면 Stop 훅이 보고서와 `verify.sh` 를 확인하고, `orch review` 가 처음 보는 세션에게 검토를 맡기고, `orch rm` 이 보관한 뒤 지운다.<br><br>**단계를 점으로 보여 준다.** 실행기가 도구 호출로 조사, 구현, 테스트, 검증을 추정하고, 검토 판정으로 검토와 수용을 정한다. |
| <img src="docs/media/web-attention-light.png" alt="사람이 볼 차례 띠에 질문과 권한 거부가 뜬 관제 화면" width="380"> | **사람이 볼 차례를 맨 위에 띄운다.** 권한 거부, 세션의 질문, 막힘은 "사람이 볼 차례" 띠와 빨간 마디로 보인다. 지휘 세션이 `orch send` 로 답하면 풀린다. |
| <img src="docs/media/web-messages-light.png" alt="작성 세션과 검토 세션의 검토 왕복, 다른 서버 세션끼리 주고받은 메시지가 연결선으로 보이는 관제 화면" width="380"> | **세션끼리 말하게 한다.** 작업 세션은 `orch-msg <상대 id> "..."` 로 다른 서버의 세션에게 묻는다. `orch review --loop` 는 반려 보고서를 작성 세션에 보내 고치게 하고 같은 검토 세션이 다시 판정한다. 오른쪽 연결선이 그 쌍을 잇는다. |

---

## 구조

```mermaid
flowchart LR
  you([사람])
  subgraph hub["지휘 서버 (이 저장소)"]
    direction TB
    conductor["지휘 세션<br/>claude + CLAUDE.md"]
    cli["bin/orch"]
    web["web/server.py<br/>수집 · 중계 · 화면 :8070"]
    conductor --> cli
  end
  subgraph a["gpu-a (로컬)"]
    direction TB
    runA["orch-run"] --> wa1["작업 세션<br/>claude -p"]
    runA --> wa2["검토 세션"]
  end
  subgraph b["gpu-b (ssh)"]
    direction TB
    runB["orch-run"] --> wb1["작업 세션<br/>claude -p"]
  end
  you -->|대화| conductor
  you -->|브라우저| web
  cli ==>|"spawn · send · review · rm"| a
  cli ==> b
  web -.->|"3초마다 상태"| a
  web -.-> b
```

| 부분 | 하는 일 |
|---|---|
| 지휘 세션 | 대화형 `claude`. `CLAUDE.md` 지침대로 일을 나누고 맡기고 거둔다. 코드는 직접 쓰지 않는다 |
| `bin/orch` | 명령줄 도구. ssh 로 각 서버의 실행기와 상태 도구를 부른다 |
| `remote/orch-run` | 서버마다 배포되는 실행기. 세션 하나를 떨어진 프로세스로 띄우고 `status.json`, `events.jsonl` 에 적는다 |
| `remote/orch-agent`, `orch-msg`, `hooks/` | 상태 수집, 세션 간 메시지, Stop 훅(보고서와 `verify.sh` 확인) |
| `web/server.py` | 수집기와 웹 서버, 세션 간 메시지 중계. 보기 전용 |

서버끼리, 서버에서 지휘 서버로는 접속하지 않는다. 모든 수집과 중계는 지휘 서버가 당겨 온다. 자세한 형식은 [`docs/CONTRACT.md`](docs/CONTRACT.md), 설계 배경은 [`docs/DESIGN.md`](docs/DESIGN.md).

### 세션 한 살이

```mermaid
stateDiagram-v2
  direction LR
  [*] --> starting: orch spawn
  starting --> running
  running --> running: orch send (턴 도중)
  running --> waiting: 권한 거부 · 질문 · 막힘
  waiting --> running: orch send (답)
  running --> done: Stop 훅 통과
  running --> failed: 종료 코드 오류
  running --> stopped: orch stop
  done --> review: orch review
  review --> running: 반려 (--loop)
  review --> accepted: 통과
  accepted --> [*]: orch rm (archive/ 에 보관)
  failed --> [*]: orch rm
  stopped --> [*]: orch rm
```

---

## 필요한 것

| 무엇 | 어디에 | 비고 |
|---|---|---|
| Linux, bash | 모든 서버 | systemd 는 관제 화면을 늘 켜 둘 때만 |
| Python 3.10 이상 | 모든 서버 | 표준 라이브러리만 쓴다. 훅은 `/usr/bin/python3` 로 부른다 |
| [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`claude`) | 작업 세션을 띄울 서버마다 | 로그인해 둔다. `PATH` 또는 `~/.local/bin/claude` |
| ssh 키 접속 | 지휘 서버 → 다른 서버 | 비밀번호 없이 `ssh user@host` 가 되어야 한다. 서버 한 대만 쓰면 필요 없다 |
| [uv](https://docs.astral.sh/uv/) | 지휘 서버 | 시험(pytest)과 그림 만들기에만 |

---

## 빠른 시작

처음에는 이 컴퓨터 한 대로 해 본다.

```bash
git clone https://github.com/zoo3323/claude-orch-harness.git ~/orch
cd ~/orch
bin/orch-setup --local          # 점검 → config/servers.json(이 컴퓨터 한 대, 이름 local) → doctor → deploy
```

서버를 더 붙이려면 `config/servers.example.json` 을 보고 `config/servers.json` 에 줄을 더한 뒤 `bin/orch deploy` 를 다시 한다.

```json
{"servers": [
  {"key": "gpu-a", "label": "gpu-a", "ssh": null,              "sandbox": false},
  {"key": "gpu-b", "label": "gpu-b", "ssh": "user@192.0.2.12", "sandbox": false}
]}
```

세션 하나를 띄우고, 일하는 중에 지시를 넣고, 거둔다.

```bash
cat > /tmp/brief.md <<'EOF'
# 과제: 예제 폴더에 hello.py 만들기
## 완료 기준
1. `python3 hello.py` 가 hello 를 찍는다
EOF
bin/orch spawn local hello --brief /tmp/brief.md --cwd ~/work/hello   # → hello-1a2b
bin/orch ls
bin/orch send hello-1a2b "인사말을 한국어로도 찍어 줘"                 # 일하는 중이면 턴 안에 들어간다
bin/orch wait hello-1a2b                                              # 끝날 때까지 조용히 기다렸다가 표 한 번
bin/orch review hello-1a2b                                            # 처음 보는 검토 세션
bin/orch rm hello-1a2b                                                # archive/ 에 보관하고 서버에서 지운다
```

지휘 세션을 연다. 저장소 폴더로 가서 "지금 상태를 표로 보고"라는 첫 지시와 함께 `claude` 를 띄운다.

```bash
bin/orch-claude                 # 이어서 하려면 bin/orch-claude -c
```

그 전에 [`CLAUDE.md`](CLAUDE.md) 의 `{{ }}` 두 곳(서버 이름, 건드리면 안 되는 것)과 [`templates/worker-rules.md`](templates/worker-rules.md) 의 서버 표를 자기 것으로 고친다. 지휘 세션의 상태 메모 `STATE.md` 는 `orch-setup` 이 빈 틀로 만든다.

관제 화면을 켠다.

```bash
python3 web/server.py                    # http://127.0.0.1:8070
bin/orch-setup --systemd                 # 또는 systemd 사용자 유닛으로 늘 켜 두기(systemd/orch-web.service)
python3 web/server.py --port 18080 --fixture tests/fixtures_web/multi   # 예시 자료로 화면만 보기
```

다른 컴퓨터에서 보려면 `ssh -L 8070:127.0.0.1:8070 user@지휘서버` 로 통로를 연다. 화면은 기본으로 127.0.0.1 에서만 듣는다.

---

## 명령

| 명령 | 하는 일 |
|---|---|
| `orch doctor` | 서버별 접속, `claude` 버전과 로그인, 배포 상태, 디스크 |
| `orch deploy [서버]` | `remote/` 를 각 서버 `~/.orch/` 에 복사(그 밖은 건드리지 않음) |
| `orch spawn <서버> <이름> --brief 파일` | 작업 세션 만들기. `--cwd`, `--desc`, `--task`, `--gpu`, `--verify verify.sh`, `--model`, `--effort` |
| `orch ls [--all]` | 도는 세션(과 보관본) 표 |
| `orch show <id> [--events N]` | 세션 하나 자세히, 최근 활동 |
| `orch send <id> "…"` | 이어서 지시. 일하는 중이면 턴 도중에, 쉬면 깨워서 |
| `orch wait <id>…` | 모두 끝날 때까지 아무것도 찍지 않고 기다렸다가 표 한 번 |
| `orch review <id> [--loop --rounds N]` | 처음 보는 검토 세션. `--loop` 는 반려면 고치고 다시 판정 |
| `orch msgs [<id>] [--full]` | 세션끼리 주고받은 메시지와 검토 왕복 |
| `orch ack <id> [--all]` | 사람 확인을 손으로 비움 |
| `orch stop <id>` / `orch rm <id>` | 멈추기 / 보관 후 지우기 |
| `orch task ls\|add\|set\|rm` | 과제 목록(관제 화면의 일 묶음 칩) |
| `orch relay --once` | 세션 간 메시지 중계를 손으로 한 번(평소에는 웹 서버가 돌린다) |

모든 명령은 `--json` 을 받는다. 지시서 양식은 [`templates/brief.md`](templates/brief.md), 검토 지시서는 [`templates/review-brief.md`](templates/review-brief.md).

| 세션 상태 | 뜻 | 화면 |
|---|---|---|
| `starting` | 띄우는 중 | 반 찬 하늘색 원 |
| `running` | 일하는 중 | 하늘색 원 |
| `waiting` | 사람 확인 대기(권한 거부, 질문, 막힘) | 빨간 마디와 위 띠 |
| `done` | 정상으로 끝남 | 초록 테두리 원(검토 통과로 수용되면 찬 원) |
| `failed` | 실패(종료 코드, 검증 실패 한도) | 주황 마름모 |
| `stopped` | `orch stop` 으로 멈춤 | 가로줄 그은 회색 원 |

---

## 턴 도중 지시 끼워 넣기

이 하네스의 특징이다. 작업 세션이 한 시간짜리 일을 하는 중에 방향을 바꾸고 싶을 때, 턴이 끝날 때까지 기다리지 않는다.

```mermaid
sequenceDiagram
  autonumber
  participant O as 지휘 세션
  participant R as orch-run (서버)
  participant C as claude -p (작업 세션)
  O->>R: orch spawn
  R->>C: 첫 지시 (stream-json 한 줄, 표준 입력은 열어 둠)
  C-->>R: 도구 호출 · 결과 (stream-json)
  O->>R: orch send "만료 시간은 설정 파일로 빼 줘"
  Note over R: inbox/001.md 에 두고<br/>"턴 도중 전달된 지시" 기록
  R->>C: user 메시지 한 줄 써 넣기
  Note over C: 돌던 도구가 끝난 직후<br/>같은 턴 안에서 받음
  C-->>R: --replay-user-messages 되돌림
  Note over R: "턴 도중 지시가<br/>세션에 들어감" 기록
  C-->>R: 계획을 바꿔 계속 … result
  Note over R: Stop 훅 통과 → done
```

<img src="docs/media/terminal-demo-last.png" alt="orch send 가 '일하는 중이라 턴 도중 전달함'을 내고, show 의 최근 활동에 턴 도중 지시가 세션에 들어간 기록이 보이는 터미널" width="100%">

실행기는 `claude -p --input-format stream-json --replay-user-messages` 로 세션을 띄우고 표준 입력을 열어 둔다. `orch send` 가 오면 user 메시지 한 줄을 써 넣고, `claude` 는 그때 돌던 도구가 끝난 직후 같은 턴 안에서 받는다. 턴이 끝난 뒤에 온 지시는 같은 프로세스의 새 턴으로 이어진다.

한계: 도구 하나(긴 전경 명령)가 끝날 때까지는 받지 못한다. 턴이 끝난 뒤 백그라운드 작업을 기다리는 동안 온 것은 다음 턴으로 간다. 자세한 것은 [`docs/DESIGN.md`](docs/DESIGN.md) 4절.

---

## 웹 화면

<table>
<tr>
<td width="50%"><img src="docs/media/web-overview-light.png" alt="밝은 화면: 서버 세 대, 세션 여덟 개, 사람이 볼 차례 하나, 검토 왕복과 주고받기 연결선"></td>
<td width="50%"><img src="docs/media/web-overview-dark.png" alt="어두운 화면: 같은 자료"></td>
</tr>
<tr><td align="center">밝은 화면</td><td align="center">어두운 화면</td></tr>
</table>

| 화면 요소 | 뜻 |
|---|---|
| 맨 위 띠 | 사람이 볼 차례(있을 때만) |
| 칩 | 일 묶음(`orch task add ... --project`). 누르면 그 묶음만 |
| 세로 나무 | 지휘 세션 → 서버 → 세션. 세션 마디에 한 줄 설명과 단계 점 |
| 단계 점 | 지난 단계는 찬 점, 지금은 퍼지는 고리, 남은 단계는 빈 점. 돌려보냄과 반려는 횟수 표시 |
| 오른쪽 연결선 | 보라 실선은 검토 왕복, 파랑 점선은 주고받기, 회색 점선은 검토 |
| 색 | 빨강 확인 필요, 주황 실패, 초록 정상으로 끝남, 하늘색 도는 중 |

좁은 창(세로 반 화면, 700~900px)에서 읽히게 만들었다. 세부(지시서, 보고서, 활동 기록)는 마디를 눌러 펼친다. 머리줄 단추로 밝은·어두운 화면을 고른다.

---

## 세션 나누는 규칙

세션을 늘리면 맞추는 비용이 든다. 기본은 **세션 하나**이고, 아래 조건이 맞을 때만 늘린다. 근거와 자세한 내용은 [`docs/PATTERNS.md`](docs/PATTERNS.md).

| 일의 모양 | 방식 | 이 하네스에서 |
|---|---|---|
| 도구 몇 번이면 끝나는 확인 | 지휘 세션이 직접 | 세션을 띄우지 않는다 |
| 보통 크기의 구현 | 만드는 세션 + 처음 보는 검토 세션 | `orch spawn` → `orch review [--loop]` |
| 폴더가 깨끗이 나뉘는 일(웹과 백엔드) | 병렬 | 세션마다 맡을 폴더를 지시서에 적는다 |
| 같은 파일을 고치는 일, 순서가 있는 일 | 한 세션에 이어서 | `orch send` 로 같은 세션에 |
| 자동 채점이 있는 일 | N개 중 최고 | 세션마다 따로 된 작업 사본. 비싸니 먼저 묻는다 |
| 시험으로 못 가리는 설계 판단 | 여러 모델의 안을 이름 가리고 평가 | 큰 결정에만 |
| 틀리면 비싼 변경(배포, 지우기) | 관점을 하나씩 준 검토 세션 여럿 + 사람 확인 | 읽기 전용으로 동시에 |

지시서와 `orch send` 에는 풀어 쓴 지시와 함께 사람의 말을 글자 그대로 붙인다. 어긋나면 원문이 먼저다.

---

## 한계

- 서버마다 `claude` 가 설치되고 로그인되어 있어야 한다. 하네스는 계정이나 비용을 관리하지 않는다.
- Linux 에서만 시험했다. 관제 화면은 보기 전용이고 인증이 없어 기본으로 127.0.0.1 에서만 듣는다.
- Claude Code 샌드박스는 서버에 bwrap 과 socat 이 있어야 돈다. 없으면 `"sandbox": false` 로 둔다. 대신 작업 세션은 `templates/worker-settings.json` 의 거부 규칙과 자동 모드 금지 목록으로 묶는다.
- 턴 도중 전달은 `claude` 실행기에서만 된다. 실행기 코드에는 다른 CLI(`--agent agy`) 를 붙인 예가 있는데, 그 CLI 의 stream-json 을 같은 `status.json`/`events.jsonl` 모양으로 옮기는 부분(`remote/orch-run`)을 고치면 다른 CLI 도 붙일 수 있다. 그 경우 지시는 턴이 끝난 뒤 전달된다.
- 관제 화면은 3초마다 ssh 로 당겨 오므로 서버가 많으면 늦어진다.

## 시험

```bash
uv run --no-project --with pytest pytest -q tests      # 가짜 claude·ssh 로 7분쯤, 토큰을 쓰지 않는다
```

진짜 서버와 `~/.orch` 는 건드리지 않는다(모두 임시 폴더).

## 그림 다시 만들기

`docs/media/` 의 그림은 모두 `docs/media/src/` 의 스크립트가 가짜 자료로 만든다.

```bash
python3 docs/media/src/make_hero.py
uv run --no-project --with playwright --with pillow --with imageio-ffmpeg --with numpy python docs/media/src/capture.py
python3 docs/media/src/terminal_demo.py /tmp/term.json
uv run --no-project --with pillow --with imageio-ffmpeg --with numpy python docs/media/src/render_terminal.py /tmp/term.json
```

GitHub README 는 mp4 를 바로 재생하지 못해 GIF 를 넣었다. 같은 내용의 mp4 는 [`docs/media/web-lifecycle.mp4`](docs/media/web-lifecycle.mp4), [`docs/media/terminal-demo.mp4`](docs/media/terminal-demo.mp4).

## 라이선스

MIT. 관제 화면의 글꼴 Pretendard 는 SIL Open Font License(`web/static/fonts/Pretendard-LICENSE.txt`).
