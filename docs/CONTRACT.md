# 하네스 형식 약속


여러 구현 세션이 같이 보는 문서다. 여기 적힌 경로, 파일 이름, 필드 이름은 바꾸지 않는다. 바꿔야 하면 보고서에 사유를 적고 오케스트레이터가 이 문서를 고친다. 배경과 요구는 `docs/DESIGN.md`.

## 1. 공통

| 항목 | 값 |
|---|---|
| 언어 | 파이썬 표준 라이브러리만(3.10 문법까지). 외부 패키지와 빌드 단계 없음. 웹 화면도 빌드 없는 HTML·CSS·JS |
| 시각 | 모든 시각은 ISO 8601, 시간대 포함(`2026-12-09T17:03:11+09:00`) |
| 파일 쓰기 | JSON 파일은 임시 파일에 쓰고 `os.replace` 로 바꾼다(읽는 쪽이 반쯤 쓴 파일을 보지 않게) |
| 서버 키 | 예: `gpu-a`(로컬), `gpu-b`(`user@192.0.2.12`). `config/servers.json` 에 둔다(아래) |
| 원격 실행 | 비대화 ssh 는 PATH 에 `~/.local/bin` 이 없다. 원격 명령은 절대 경로나 `export PATH=$HOME/.local/bin:$PATH` 로 시작한다. tmux 에 기대지 않는다 |
| 서버에서 지휘 서버로 | 서버가 지휘 서버로 접속하는 길에 기대지 않는다. 모든 수집은 지휘 서버(gpu-a)가 당겨 온다 |
| 테스트 | `/usr/bin/python3 -m unittest discover -s tests`. 가짜 `claude`(`tests/fake_claude`)와 가짜 `agy`(`tests/fake_agy`)로 토큰 없이 돈다 |

`config/servers.json` 은 `orch` 와 웹 수집기가 같이 읽는다.

```json
{"servers": [{"key": "gpu-b", "label": "gpu-b", "ssh": "user@192.0.2.12", "gpu": "RTX 16GB", "sandbox": false}]}
```

| 필드 | 뜻 |
|---|---|
| `key`, `label` | 서버 키와 화면 이름 |
| `ssh` | 접속 대상. 지휘 서버(gpu-a, 로컬)는 `null` |
| `gpu` | 표시용 GPU 이름 |
| `sandbox` | 그 서버에서 Claude Code 샌드박스가 실제로 도는지. 없으면 거짓. 샌드박스는 bwrap·socat 이 있어야 돈다. 모르면 `false` 로 둔다 |

## 2. 저장소 배치(지휘 서버의 저장소 폴더)

| 경로 | 내용 | 맡는 세션 |
|---|---|---|
| `bin/orch` | 오케스트레이터용 명령줄 도구 | A |
| `orchlib/` | `orch` 의 모듈 | A |
| `remote/orch-run` | 작업 세션 실행기. 각 서버 `~/.orch/bin/` 에 배포 | A |
| `remote/orch-agent` | 서버 상태 한 번에 내는 도구. 각 서버 `~/.orch/bin/` 에 배포 | A |
| `remote/hooks/` | 작업 세션용 훅 스크립트. 각 서버 `~/.orch/hooks/` 에 배포 | C |
| `templates/` | 작업 세션 설정 양식, 지시서 양식, 작업 세션에 붙이는 규칙 | C |
| `hooks/` | 오케스트레이터 세션(이 폴더)의 상태 훅 | C |
| `.claude/settings.json` | 오케스트레이터 세션의 훅 등록 | C |
| `web/` | 수집기와 웹 서버, 화면 | B |
| `systemd/orch-web.service` | 사용자 유닛 파일 | B |
| `tests/` | `tests/test_<영역>_*.py`. 세션마다 자기 영역 이름으로 | 각자 |
| `config/servers.json` | 서버 목록 | A |
| `config/agent.json` | 기본 실행기(`agy`\|`claude`)와 기본 모델 설정 | A |
| `config/messaging.json` | 세션 간 메시지 한도(13절) | |
| `remote/orch-msg` | 작업 세션이 다른 세션에게 말하는 도구. 각 서버 `~/.orch/bin/` 에 배포(13절) | |
| `orchlib/messages.py`, `orchlib/relay.py` | 메시지 기록, 왕복 상태, 화면용 `links`, 지휘 서버 중계(13절) | |
| `state/` | 실행 중 상태(git 제외) | |
| `archive/<run_id>/` | 지운 세션의 보관본(git 제외) | A |

## 3. 실행 폴더(각 서버 `~/.orch/runs/<run_id>/`)

`run_id` 는 `<이름>-<16진 4자리>`. 이름은 영문 소문자, 숫자, 하이픈.

| 파일 | 쓰는 쪽 | 내용 |
|---|---|---|
| `brief.md` | `orch spawn` | 지시서. 첫 프롬프트로 그대로 들어간다 |
| `meta.json` | `orch spawn` | 바뀌지 않는 정보(4절) |
| `settings.json` | `orch spawn` | `templates/worker-settings.json` 을 채운 것. `claude --settings` 로 넘긴다 |
| `verify.sh` | `orch spawn`(선택) | 과제별 검증 명령. 0 이면 통과 |
| `status.json` | `orch-run` | 상태(5절). 훅은 `verify` 필드만 고친다 |
| `events.jsonl` | `orch-run` | 활동 기록(6절). 줄 단위로 덧붙임 |
| `raw.jsonl` | `orch-run` | `claude` 또는 `agy` 의 stream-json 원본 |
| `result.md` | 작업 세션 | 결과 보고서. 실제 실행 결과를 붙인다 |
| `inbox/` | `orch-run send`, `orch-run deliver` | 이어서 보내는 지시와 메시지(`NNN.md`). `deliver` 로 들어온 것은 옆에 `NNN.json`(`from`, `from_server`, `kind`, `ts`, `msg_id`)을 둔다 |
| `outbox/` | `orch-msg` | 이 세션이 다른 세션에게 보낸 메시지(`NNN.json`: `to`, `from`, `from_server`, `ts`, `text`, 선택 `kind`). 중계가 처리하면 `relay`(`at`, `state`, `detail`)가 붙는다(13절) |
| `rules.md` | `orch spawn` | 작업 세션 규칙(`templates/worker-rules.md`). `claude` 는 `--append-system-prompt`, `agy` 는 첫 프롬프트 앞에 붙여 넘긴다 |

실행기와 훅이 혼자 쓰는 파일도 같은 폴더에 생긴다. 다른 쪽은 읽지 않는다.

| 파일 | 쓰는 쪽 | 내용 |
|---|---|---|
| `runner.json` | `orch-run` | 에이전트(`claude`\|`agy`)의 pid, 실제 명령, 처리한 inbox 목록(`inbox_done`, 턴 도중 전달한 것은 써 넣은 때 더한다), `claude` 표준 입력을 열어 두었는지(`stdin_open`, 6절 "턴 도중 전달"), `agy` 의 `conversation_id` |
| `runner.log`, `stderr.log` | `orch-run` | 실행기 자신의 출력, `claude` 의 stderr |
| `stop_requested` | `orch-run stop` | 멈춤 요청 표시. 실행기가 이것을 보고 `stopped` 로 끝낸다 |
| `.lock` | `orch-run` | 실행 폴더 잠금(spawn, send, 끝내기) |
| `.status.lock` | `orch-run`, Stop 훅 | `status.json` 을 읽고 고쳐 쓰는 동안 잡는 잠금 |
| `.stop_gate_count` | Stop 훅 | 연속으로 돌려보낸 횟수 |
| `.outbox.lock` | `orch-msg` | outbox 번호 매기기 잠금 |

`orch-run pack` 은 `raw.jsonl`, `.lock`, `.status.lock` 을 빼고 보관한다.

작업 세션이 일하는 폴더(`cwd`)는 실행 폴더가 아니라 `meta.json` 의 `cwd` 다. 작업 세션과 훅은 환경 변수 `ORCH_RUN_DIR`, `ORCH_RUN_ID`, `ORCH_SERVER` 로 실행 폴더를 안다.

## 4. `meta.json`

```json
{
  "id": "runner-3fa2", "server": "gpu-b", "name": "runner", "task": "0",
  "desc": "실행기와 명령줄 도구 만들기", "kind": "work",
  "agent": "agy", "model": "gemini-4-carbon-medium", "effort": null, "gpu": false,
  "cwd": "~/work/demo", "session_id": null,
  "sandbox": false, "review_of": null, "created_at": "..."
}
```

`agent` 는 실행기 종류(`"agy"` 또는 `"claude"`). 이 필드가 없는 예전 세션과 보관본은 `"claude"` 로 본다. `agy` 일 때는 모델 ID 자체에 수준이 들어 있으므로 `effort` 와 `session_id` 는 `null` 이고, 첫 `init` 사건에서 받은 `conversation_id` 를 `runner.json` 에 저장해 이어 하기(`--conversation`)에 쓴다. `claude` 일 때는 기존처럼 `"model": "opus"`, `"effort": "medium"`, `"session_id": "<uuid>"` 모양이다. `orch ls` 와 관제 화면은 `agy` 세션의 모델을 `agy/<모델>` 로 표시해 `claude` 세션과 구별한다.

`desc` 는 이 세션이 어떤 작업인지 평범한 한국어 한 줄(40자 안팎). `orch spawn --desc` 로 받고, 주지 않으면 지시서의 첫 제목 줄(`# ` 뒤)에서 "과제:", "과제 1a:", "지시서:" 같은 머리말을 뗀 것(60자에서 자름, 제목이 없으면 빈 문자열)을 쓴다. `orch review` 로 뜬 세션은 "<대상 이름> 결과 검토". 이 필드가 없는 예전 세션과 보관본은 웹 수집기가 지시서 첫 제목으로 대신한다(9절). 뽑는 코드는 `orchlib/store.py` 의 `desc_from_brief` 하나를 같이 쓴다. `kind` 는 `work` 또는 `review`. `review_of` 는 검토 세션일 때 대상 `run_id`. `gpu` 가 참인 세션은 한 서버에 동시에 하나만 허용한다(`orch spawn` 이 종료 코드 4 로 거절). `sandbox` 는 실제로 쓴 값이다. 정하는 순서는 10절.

## 5. `status.json`

```json
{
  "id": "runner-3fa2", "state": "running", "pid": 12345,
  "started_at": "...", "updated_at": "...", "ended_at": null,
  "last_activity_at": "...", "current": "tests/test_run.py 실행",
  "turns": 12, "cost_usd": 0.41, "exit_code": null,
  "result_present": false,
  "verify": {"state": "none", "at": null, "detail": ""},
  "needs_human": [{"ts": "...", "kind": "permission", "text": "git push 거부됨"}],
  "stage": "테스트", "stage_since": "...", "bounces": 1,
  "run_started_at": "...", "active_s": 0
}
```

`started_at` 은 처음 띄운 시각이고 바뀌지 않는다. `run_started_at` 은 이번 실행(처음 또는 쉬다가 `orch send`, 메시지로 깨워진 실행)이 시작된 시각, `active_s` 는 앞 실행들이 실제로 돈 초의 합이다(깨울 때 실행기가 앞 실행의 `run_started_at`~`ended_at` 을 더한다). 줄 세운 메시지는 같은 실행 안에서 이어지므로 둘을 바꾸지 않는다. `orch ls`, `orch show` 의 경과는 `active_s` + (`ended_at`, 도는 중이면 지금) - `run_started_at` 이다. 쉬던 시간은 넣지 않는다. 두 필드가 없는 예전 실행기의 세션은 `started_at` 부터 센다.

**result 뒤에 끝나지 않는 claude.** 진짜 claude(2.1.341 에서 확인)는 `run_in_background` 작업을 걸고 턴을 끝내면 `result` 를 먼저 내고 아무것도 찍지 않고 살아 있다가, 작업이 끝나면 `system` 의 `task_updated`(`patch.status: completed`), `task_notification`, `background_tasks_changed`(`tasks: []`), 새 `init` 을 내고 새 턴을 돌아 `result` 를 또 낸 뒤 끝난다. 기다리는 동안 백그라운드 셸은 claude 의 자손 프로세스다. 그래서 실행기는 마지막 `result` 뒤(새 `init` 이 오면 다시 셈) 다음 가운데 하나라도 있으면 정상 대기로 보고 끝내지 않는다: 열린 백그라운드 작업(`background_tasks_changed.tasks`, `task_started`(`is_backgrounded`), `task_updated`/`task_notification` 의 끝 상태로 따라감. 백그라운드 Bash 와 비동기 Agent 가 여기 나온다), `ScheduleWakeup` 으로 예약한 깨우기(결과 글의 "(in N초s)" 로 잡은 시각 + `ORCH_WAKE_MARGIN` 초(기본 300)까지. 진짜 claude 는 분 경계로 올려 잡아 60초를 줘도 94초 뒤 깨어났고, 기다리는 동안 사건 줄도 자손 프로세스도 없다), `CronCreate` 로 건 예약 작업(`CronDelete` 로 지울 때까지), 살아 있는 자손 프로세스. 정상 대기 동안 `state` 는 `running` 그대로이고 `current` 가 "턴 끝, 백그라운드 대기(1개: 설명)", "턴 끝, 예약 깨우기 대기(01:20)", "턴 끝, 예약 작업(cron) N개 대기", "턴 끝, 자식 프로세스 N개 대기" 가운데 하나가 되며, 백그라운드 작업 수가 바뀔 때 `events.jsonl` 에 `note`("백그라운드 작업 N개: ...")를 남긴다. 셋 다 없고 `ORCH_RESULT_GRACE` 초(기본 600) 동안 출력도 없으면 `claude` 프로세스 묶음을 끝내고 `note`("... claude 가 끝나지 않아 실행기가 끝냄")를 남긴다. 이때 종료 코드는 신호 값이라 보지 않고 0 으로 쳐서 아래 표대로 정한다(성공한 result 와 보고서가 있으면 `done`, 오류 result 면 `failed`). 줄 세운 메시지가 있으면 이어서 돈다. 근거가 애매하면 끝내지 않는 쪽이다.

| `state` | 뜻 | 화면 문구 |
|---|---|---|
| `starting` | 실행기가 떴고 `claude` 첫 출력 전 | 시작 중 |
| `running` | 일하는 중 | 실행 중 |
| `waiting` | 끝났지만 `needs_human` 이 남아 있음 | 사람 확인 대기 |
| `done` | 정상 종료, `result.md` 있음, 검증 통과(또는 검증 없음) | 완료 |
| `failed` | 비정상 종료, 보고서 없음, 검증 실패 중 하나 | 실패 |
| `stopped` | `orch stop` 으로 멈춤 | 멈춤 |

**단계.** 세션이 작업 흐름의 어디쯤인지(지시를 받아 조사하고, 고치고, 스스로 테스트하고, 끝내기 전에 Stop 훅이 검증하고, 처음 보는 세션이 검토한 뒤 받는다). 이름은 화면에 그대로 쓴다.

| 순서 | 작업 세션 | 검토 세션 | 정하는 쪽과 근거 |
|---|---|---|---|
| 1 | 조사 | 조사 | 실행기. 시작부터. 읽기, 찾기, 테스트가 아닌 명령 |
| 2 | 구현 | 확인 | 실행기. 작업 세션은 Edit, Write, MultiEdit, NotebookEdit 이나 셸로 파일에 쓰기(`sed -i`, `tee`, `cat >`, 코드 파일로 `>`, `.write(`)가 시작됨. 검토 세션은 테스트로 보이는 명령을 돌림 |
| 3 | 테스트 | 판정 | 실행기. 작업 세션은 테스트로 보이는 Bash(pytest, unittest, npm test, go test, cargo test, make test, verify.sh, `test_*.py` 등). 쓰기와 테스트가 한 명령에 있으면 테스트. 검토 세션은 실행 폴더에 보고서를 쓰거나 Stop 훅이 돎. 판정이 나오면 수집기가 판정으로 둔다 |
| 4 | 검증 | | 실행기. Stop 훅이 시작됨(`hook_started`, `hook_event: Stop`) |
| 5 | 검토 | | 수집기. 작업 세션이 `done` 이고 통과한 검토가 아직 없음(검토 중이거나 검토가 안 붙음). 가장 늦게 시작한 검토가 반려면 이 단계에 `verdict: "반려"` |
| 6 | 수용 | | 수집기. 그 세션을 대상으로 한 검토(`meta.review_of`) 가운데 하나라도 보고서 앞 10줄에 "판정: 통과"가 있음, 또는 보관됐고 반려가 아님 |

돌아가는 길: 테스트나 검증 뒤에 다시 파일을 고치면 구현. Stop 훅이 돌려보내면(`hook_response`, `hook_event: Stop`, 종료 코드가 0 이 아님) 구현(검토 세션은 확인)으로 가고 `bounces` 를 하나 늘린다. `orch send` 로 이어진 지시가 시작되면 조사. 실행 폴더 안의 파일(`result.md` 등) 쓰기는 단계를 바꾸지 않는다. 규칙은 `remote/orch-run` 의 `next_stage` 한 함수에 있고 틀릴 수 있다는 전제로 단순하게 둔다. 단계가 바뀔 때마다 `events.jsonl` 에 `note` 로 "단계: 구현" 같은 줄을 남긴다.

| 필드 | 뜻 |
|---|---|
| `stage` | 위 1~4단계(검토 세션은 1~3) 가운데 지금 것. 실행기가 시작할 때 조사로 둔다. `state` 가 끝난 뒤에도 마지막 값을 둔다 |
| `stage_since` | 그 단계에 들어온 시각 |
| `bounces` | Stop 훅이 돌려보낸 횟수 |
| `stage_guessed` | `orch-agent` 만 붙인다. `stage` 를 적지 않던 예전 실행기의 세션이면 `events.jsonl` 로 같은 규칙을 다시 돌려(`stage_from_events`) 채우고 참으로 둔다. events 에는 Stop 훅 시작이 남지 않아 이 경우 검증 단계는 나오지 않는다 |

`verify.state` 는 `none`, `pass`, `fail`. `needs_human.kind` 는 `permission`(권한 거부), `question`(세션이 사용자에게 물음), `blocked`(그 밖에 사람이 풀어야 하는 일. Stop 훅이 8번 돌려보내고 놓아 줄 때 하나 남긴다). `current` 는 지금 하는 일 한 줄(80자 이내, 평범한 한국어 또는 명령 요약). 실행기가 죽어 `pid` 가 없는데 `state` 가 `running` 이면 `orch-agent` 가 `failed` 로 고쳐서 낸다.

`status.json` 은 실행기와 Stop 훅이 같이 쓴다. 둘 다 `.status.lock` 을 잡고 읽은 뒤 고쳐 쓴다. 실행기는 쓸 때 파일의 `verify` 를 그대로 두고, 파일에 있는데 자기에게 없는 `needs_human` 항목을 덧붙인다(훅이 남긴 `blocked` 를 덮지 않는다). `needs_human` 에서 항목이 빠지는 때는 셋이다. (가) 권한 거부(`permission`) 뒤 세션이 다른 도구를 부르거나 턴이 성공으로 끝나면 실행기가 그 `permission` 항목을 뺀다(스스로 이어 간 것이므로. `events.jsonl` 의 `denied` 줄과 "사람 확인에서 뺌(...)" `note` 는 남는다). `question`, `blocked` 는 그대로다. (나) 오케스트레이터의 이어진 지시(`orch send`)가 시작되면 전부 뺀다. (다) `orch ack <id> [--all]` 이 뺀다(기본은 `permission` 만, `--all` 은 전부. 실행 중에도 통함). 뺀 항목의 열쇠 `ts|kind|text` 는 `status.json` 의 `human_acked`(최근 500개)에 남고, 실행기는 디스크와 메모리를 합칠 때 이 목록에 있는 항목을 되살리지 않는다(예전에는 디스크에서만 지우면 실행기가 메모리 값으로 다시 써서 되살아났다). 그래서 권한 거부만으로는 `waiting` 이 되지 않고, 세션이 멈춰 기다리는 질문과 막힘만 사람 확인으로 남는다. 이 규칙이 없는 옛 실행기가 이미 돌고 있을 때를 위해 보는 쪽도 거른다(`orchlib/store.py` 의 `human_pending`). 세션이 `running` 이고 `updated_at` 이나 `last_activity_at` 이 그 `permission` 항목의 `ts` 보다 5초 넘게 뒤면 관제 화면의 "사람이 볼 차례"(`/api/state` 의 `needs_human` 과 세션별 `status.needs_human`, `/api/run`)와 `orch ls --json`, `orch show`, `orch wait` 에 올리지 않는다. `status.json` 은 고치지 않는다.

실행기가 끝날 때 상태는 위에서부터 먼저 맞는 것으로 정한다. 남은 사람 확인(질문, 막힘)과 보고서 없음이 겹치면 `waiting` 이 먼저다(사람이 풀어야 다음이 되므로).

| 순서 | 조건 | `state` |
|---|---|---|
| 1 | `stop_requested` 가 있음 | `stopped` |
| 2 | 마지막 턴이 오류로 끝남(종료 코드가 0 이 아니어도 오류 요약 우선) | `failed` |
| 3 | 에이전트(`claude`\|`agy`) 종료 코드가 0 이 아님, 또는 `result` 없이 종료됨 | `failed` |
| 4 | `needs_human` 이 남아 있음 | `waiting` |
| 5 | `result.md` 가 없거나 비었음 | `failed` |
| 6 | `verify.state` 가 `fail` | `failed` |
| 7 | 그 밖 | `done` |

## 6. `events.jsonl`

한 줄에 하나.

```json
{"ts": "...", "kind": "tool", "summary": "Bash: python3 -m unittest", "detail": "..."}
```

**`msg` 줄(세션 간 통신, 화면이 읽는 모양).** 세션이 다른 세션과 주고받은 메시지 하나는 양쪽 `events.jsonl` 에 한 줄씩 남는다. 다른 줄과 같은 `ts`, `kind`, `summary`, `detail` 에 두 필드를 더한다. 보낸 쪽 줄은 `orch-msg` 가(왕복의 자동 전달은 중계가 `orch-run msg-event` 로), 받은 쪽 줄은 `orch-run deliver` 가 inbox 에 넣을 때 쓴다. `events.jsonl` 을 실행기 밖에서 쓰는 것은 이 셋뿐이고 모두 한 줄 덧붙이기다. `detail` 은 머리말을 뺀 본문이다. 중계를 거친 줄에는 `msg_id`(13절의 메시지 id)도 붙고, 같은 id 와 방향의 줄은 두 번 쓰지 않는다.

```json
{"ts": "...", "kind": "msg", "dir": "out", "peer": "review-loader-fix-7a11",
 "summary": "보냄 review-loader-fix-7a11: 고쳤습니다. 빈 줄 분기를 load_rows 로 옮김", "detail": "전문(4,000자에서 자름)"}
```

| 필드 | 뜻 |
|---|---|
| `dir` | `out`(이 세션이 보냄), `in`(이 세션이 받음) |
| `peer` | 상대 `run_id`. 오케스트레이터가 보낸 것은 `orchestrator` |
| `summary` | `"보냄 <peer>: <첫 줄>"` 또는 `"받음 <peer>: <첫 줄>"`. 화면은 앞의 "보냄 <peer>:" 를 떼고 상대 이름과 말을 따로 그린다 |

`kind` 는 `start`, `text`(세션의 말), `tool`(도구 호출), `tool_result`, `denied`(권한 거부), `hook`(훅이 돌려보냄. 실행기가 `--include-hook-events` 로 받은 `hook_response` 가운데 종료 코드가 0 이 아닌 것, 또는 `agy` 세션에서 `result.md` 누락이나 `verify.sh` 실패로 돌려보낸 것), `send`(이어진 지시. 턴 도중 전달이면 `midturn: true` 와 `inbox` 가 붙고 요약이 "턴 도중 전달된 지시(NNN.md): …" 또는 "턴 도중 전달된 메시지(NNN.md, 보낸 id 가 보냄)", result 순간에 이어 넣은 것은 `midturn: false` 와 "턴 끝에 이어 넣은 …". 아래 "턴 도중 전달"), `result`(턴 끝), `error`, `note`(단계가 바뀐 기록 "단계: 구현" 도 여기), `msg`(세션 간 메시지, 위). `summary` 는 200자 이내 한 줄. `detail` 은 선택이고 4,000자에서 자른다.

**턴 도중 전달.** `claude` 실행기는 `claude -p --input-format stream-json --replay-user-messages` 로 띄워 첫 지시를 user 메시지 한 줄(`{"type":"user","message":{"role":"user","content":"…"}}`)로 넣고 표준 입력을 열어 둔다(`runner.json` 의 `stdin_open: true`). 일하는 중에 `send`/`deliver` 로 inbox 에 들어온 것은 실행기의 주입 스레드가 `ORCH_INJECT_INTERVAL` 초(기본 0.5)마다 보고 `NNN` 순서대로 같은 모양 한 줄로 써 넣는다. claude 는 그것을 지금 도구 호출이 끝난 뒤 같은 턴 안에서 받는다(2.1.347 에서 확인. 도구 하나가 오래 걸리면 그 도구가 끝날 때까지는 못 받는다). 써 넣으면 `inbox_done` 에 더하고 `send`(`midturn: true`)를 남기며, 오케스트레이터 지시면 사람 확인을 모두 풀고 동료 메시지면 풀지 않는다(5절과 같은 규칙). claude 가 받은 메시지를 되돌려 찍으면(`--replay-user-messages`) `note` "턴 도중 지시가 세션에 들어감(NNN.md)" 을 남긴다. `result` 가 오면 밀린 것이 있고 오류 result 가 아니면 바로 써 넣어 같은 프로세스가 새 턴으로 잇게 하고(`send` "턴 끝에 이어 넣은 …"), 없으면 표준 입력을 닫는다(`stdin_open: false`). 닫은 뒤의 동작은 예전과 같다(백그라운드 대기, claude 가 끝나면 남은 inbox 로 `--resume`). 써 넣기, `inbox_done` 더하기, 표준 입력 닫기는 모두 `.lock` 을 잡고 하고 `send`/`deliver` 도 `.lock` 을 잡고 `stdin_open` 을 보므로, `midturn: true` 를 돌려받은 메시지는 반드시 그 claude 의 표준 입력으로 들어가고 두 번 들어가지 않는다. 써 넣었는데 claude 가 되돌려 찍지도 않고 그 뒤 `result` 도 없이 끝나면 `inbox_done` 에서 빼고 `note`("…다시 보낼 차례로 되돌림")를 남겨 다음 실행이 처음부터 보내게 한다. 표준 입력 파이프는 1MB 로 넓힌다(`F_SETPIPE_SZ`). `agy` 실행기는 이 방식을 쓰지 않고 예전처럼 지금 턴 뒤에 잇는다(끼어들기 미지원, 시험하지 않음). 이 기능이 없는 옛 실행기는 `stdin_open` 을 쓰지 않으므로 `send` 가 `midturn: false`(턴 뒤 이어짐)로 알린다.

**`agy` stream-json 사건 대응표.** `agy` 의 원본 줄은 `raw.jsonl` 에 그대로 쌓고, `events.jsonl` 과 `status.json` 에는 다음 규칙으로 옮긴다(`cost_usd` 는 `agy` 가 비용을 주지 않으므로 `null` 로 비운다).

| `agy` 사건(`raw.jsonl`) | `events.jsonl` 기록 | `status.json`·실행기 동작 |
|---|---|---|
| `{"event": "init", "conversation_id": "...", "init": {"model", "permission_mode", ...}}` | `note`: `"agy 시작: 모델 <모델>, 권한 <모드>"` | `state: "running"`, `current: "세션 시작됨"`, `runner.json` 에 `conversation_id` 저장 |
| `step_update` (`step_type: "agent_response"`, `text_delta`, `state: "ACTIVE"\|"DONE"`) | `step_index` 별로 조각을 모아 `DONE`/`ERROR` 에 `text` 한 줄(200자 넘으면 `detail` 에 전문) | `current` 를 첫 줄로 갱신 |
| `step_update` (`step_type: "tool"`, `state: "ACTIVE"`) | `tool`: `"<도구>: <명령 또는 경로>"`(`CommandLine`, `Path` 등을 `claude` 와 같은 한 줄 모양으로 요약), `detail` 에 `parameters` JSON | `current` 갱신, `next_stage` 로 단계 추정(`edit_file`/`write_file` 등은 구현, `run_command` 테스트 명령은 테스트). `ask_question` 은 `needs_human`(`question`), `schedule` 은 예약 대기 반영 |
| `step_update` (`step_type: "tool"`, `state: "DONE"\|"ERROR"`) | `tool_result`: `"<도구> 결과: <첫 줄>"` 또는 `"<도구> 오류: <첫 줄>"`, `detail` 에 출력/오류 | `last_activity_at` 갱신 |
| `{"event": "result", "result": {"status", "num_turns", "duration_seconds", "usage", "denied_actions", ...}}` | `result`: 첫 턴은 `"턴 끝: <status>, <N>턴, <초>초, 토큰 <합계>(입력 <in>/출력 <out>)"`, 같은 대화 이어 하기(`--conversation`)는 이번 턴 증분과 대화 누적을 함께 표기(`"<증분>턴(누적 <총>턴), <증분>초(누적 <총>초), 토큰 <증분>(입력 <in>/출력 <out>, 누적 <총>)"`). `status` 가 `SUCCESS` 가 아니거나 `error`/`finished_reason` 이 오류면 `error` 추가. `denied_actions` 항목마다 `denied` 추가 | 대화 누적 `num_turns` 를 중복 합산 없이 `turns` 에 반영, `cost_usd: null`. `denied_actions` 가 있으면 `needs_human`(`permission`)에 남겨 세션이 `waiting` 으로 끝남 |
| `result` 뒤 `result.md` 및 `verify.sh` 확인(`agy` 전용) | `result.md` 누락 시 `hook`("결과 보고서(Stop result.md) 누락으로 돌려보냄..."), `verify.sh` 통과 시 `note`("검증(verify.sh) 통과"), 실패 시 `hook`("검증(Stop verify.sh) 실패로 돌려보냄...") | `stage: "검증"`, `result.md` 누락은 연속 최대 8번 `--conversation` 으로 돌려보내고 초과 시 `failed`. `verify.sh` 는 `status.json` 의 `verify` 갱신, 실패 시 출력을 붙여 연속 최대 8번 돌려보내고 초과 시 `needs_human` 에 `blocked` |

## 7. `orch-agent snapshot` 출력(JSON 한 덩어리)

```json
{
  "server": "gpu-b", "host": "gpu-b", "ts": "...", "agent_version": 1,
  "claude_version": "2.1.332",
  "resources": {
    "cpu_pct": 12.5, "load1": 0.8, "cores": 16,
    "mem_used_gb": 2.1, "mem_total_gb": 31.0,
    "disk_free_gb": 97.0, "disk_total_gb": 457.0,
    "gpu": {"name": "RTX 5080", "util_pct": 0, "mem_used_mb": 10, "mem_total_mb": 16303,
            "temp_c": 41, "procs": [{"pid": 1, "mem_mb": 900, "ours": true}]}
  },
  "runs": [{"meta": {}, "status": {}, "recent_events": []}]
}
```

`recent_events` 는 마지막 5줄. `ours` 는 그 프로세스가 하네스 실행 폴더에서 나온 것인지. `orch-agent` 는 읽기만 하되 5절의 죽은 실행기 보정만 예외다. `server` 는 배포 때 둔 `~/.orch/server.json` 의 서버 키, `host` 는 호스트 이름이다. 화면과 `orch` 는 `config/servers.json` 의 키를 쓰므로 이 값에 기대지 않는다.

서버의 두 도구가 받는 하위 명령은 다음과 같다. 웹은 `snapshot`, `run` 만 쓴다.

| 명령 | 내용 |
|---|---|
| `orch-agent snapshot` | 위 JSON |
| `orch-agent run <id>` | `{"meta", "status", "brief", "result", "events"}`(events 는 마지막 300줄) |
| `orch-agent doctor` | 파이썬, `claude`·`agy` 버전과 로그인 여부, 디스크, GPU, 배포된 파일, 세션 수 |
| `orch-run spawn <id>` | 표준 입력의 tar 를 실행 폴더로 풀고 자리표시를 채운 뒤, `claude` 면 설정 읽힘을, `agy` 면 설치·실행 가능 여부를 확인하고(10절) 떨어진 실행기를 띄운다 |
| `orch-run send <id>` | 표준 입력의 글을 `inbox/NNN.md` 로 두고, 쉬고 있으면 `claude` 는 `--resume`, `agy` 는 `--conversation` 으로 잇는다. 일하는 중이면 `claude` 는 그 턴 안에 들어가고(6절 "턴 도중 전달", 결과의 `midturn: true`), `agy` 와 옛 실행기는 지금 턴 뒤에 이어진다 |
| `orch-run deliver <id>` | 표준 입력 JSON `{from, from_server, kind, text, body, allow_wake, msg_id}`. `msg_id` 로 이미 넣은 것이면 아무것도 쓰지 않고 그때의 `inbox` 와 `dup: true` 를 돌려준다. "실행 중이라 줄 세움"은 실행기가 살아 있고 `state` 가 `starting`/`running` 일 때만이고, 끝 상태가 적힌 뒤 프로세스가 아직 살아 있는 틈이면 새 실행기로 깨운다(send 도 같음). `body`(머리말 붙은 글)를 inbox 에 두고 `text` 로 `msg`(in) 줄을 남긴 뒤 send 와 같이 잇는다. `from` 이 `orchestrator` 가 아니면 깨울 때 `needs_human` 을 비우지 않고, 멈춘 세션에는 넣지 않으며(`{"ok": false, "reason": "stopped"}`), `allow_wake` 가 거짓이고 쉬고 있으면 넣지 않는다(`reason: "wake_limit"`). 결과 `{ok, inbox, queued, woke, midturn, state}`(`midturn` 은 실행기가 표준 입력을 열어 둔 claude 라 그 턴 안에 들어감) |
| `orch-run msg-event <id>` | 표준 입력 JSON `{dir, peer, text, msg_id}` 로 `msg` 한 줄(같은 `msg_id` 와 방향이 끝 2,000줄에 있으면 쓰지 않음) |
| `orch-run human <id>` | 표준 입력 JSON `{kind, text}` 를 `needs_human` 에 더한다(같은 글은 한 번). `done` 이면 `waiting` 으로 |
| `orch-run ack <id>` | 표준 입력 JSON `{all}`. `needs_human` 에서 `permission`(all 이면 전부)을 빼고 열쇠를 `human_acked` 에 적는다. `waiting` 이었고 남은 것이 없으면 끝날 때 규칙대로 `done`(보고서 있고 검증 실패 아님) 또는 `failed`. `{ok, id, cleared, left, state}` |
| `orch-run outbox-ack <id> <파일>` | 표준 입력 JSON 을 `outbox/<파일>` 의 `relay` 로 적는다 |
| `orch-agent outbox` | 중계용. `{"server", "ts", "runs": {id: {name, kind, review_of, inbox_done, state, alive, started_at, ended_at, result_present}}`(`inbox_done` 은 `runner.json` 의 처리한 inbox 목록), "pending": [{run_id, file, msg}]}`(`relay` 가 없는 outbox 파일만) |
| `orch-run stop <id>` | 그 세션의 프로세스 묶음을 끝내고 `stopped` 로 둔다 |
| `orch-run status <id>` | `status.json`(죽은 실행기 보정 포함) |
| `orch-run diff <id>` | 검토용 바뀐 내용. cwd 가 git 이면 `git diff`, 아니면 보고서가 말한 파일 목록 |
| `orch-run pack <id>` | 보관용 tar 를 표준 출력으로 |
| `orch-run rm <id>` | 실행 폴더를 지운다. 실행 중이면 종료 코드 5 |

## 8. 지휘 서버의 상태 파일(`<저장소>/state/`)

| 파일 | 쓰는 쪽 | 내용 |
|---|---|---|
| `orchestrator.json` | 오케스트레이터 세션의 훅 | `{"state": "working"\|"waiting", "current": "한 줄", "last_activity_at": "...", "session_id": "..."}` |
| `tasks.json` | `orch task` | `{"tasks": [{"id": "0", "title": "하네스 구축", "project": "하네스", "state": "todo"\|"doing"\|"done"\|"hold", "note": "", "runs": ["runner-3fa2"]}]}`. `project` 는 어느 일 묶음인지(없거나 빈 문자열이면 묶음 없음). `orch task add --project`, `orch task set --project` 로 다룬다. 세션은 과제를 통해 묶음에 속한다 |
| `human.jsonl` | `orch`, 웹 수집기 | 사람을 기다린 순간의 누적 기록. `{"ts", "server", "run_id", "kind", "text", "resolved_at"}`. 원격 `status.json` 의 `needs_human` 을 옮겨 적는다. `orch ls/show/wait/rm` 이 볼 때, 그리고 웹 수집기가 3초마다 받을 때 덧붙인다. 둘 다 `orchlib/store.py` 의 `human_sync` 를 쓰고 (server, run_id, ts, text) 가 같으면 겹친 것으로 본다. `orch send` 가 그 세션 것에 `resolved_at` 을 적는다 |
| `runs_index.json` | `orch` | 세션 id 에서 서버를 찾는 색인. `{"<run_id>": {"server", "created_at", "kind", "archived_at"}}` |
| `messages.jsonl` | 중계, `orch send` | 모든 메시지 한 줄씩. `{"ts", "id", "from", "from_server", "to", "to_server", "kind", "text", "state", "woke", "queued", "detail"}`. `kind` 는 `msg`, `question`, `answer`, `note`(세션이 `orch-msg` 로), `review_loop`(왕복 자동 전달), `notice`(하네스가 보낸 세션에게 돌려준 알림), `orchestrator`(`orch send`). `state` 는 `delivered`, `rejected`(받는 세션 없음, 보관됨, 멈춤), `blocked`(한도). `id` 는 겹침 방지 열쇠로 원격 `deliver` 의 `msg_id` 와 같다: `<보낸 id>/<outbox 번호>`, `notice/<원래 id>`, `loop/<검토 id>/<왕복 번호>/r`(반려 근거) 또는 `/w`(고친 답), `orch/<받는 id>/<inbox>`. 같은 `id` 는 한 줄만 |
| `loops.json` | `orch review --loop`, 중계 | 왕복 상태. `{"<검토 id>": {"writer", "writer_server", "reviewer", "reviewer_server", "max_rounds", "round", "state": "open"\|"passed"\|"stopped", "phase": "reviewing"\|"fixing", "created_at", "updated_at", "await_review", "await_writer", "note"}}`. `await_*` 는 그 세션에 마지막으로 전달한 inbox 파일 이름(첫 검토는 `null`) |
| `relay.lock` | 중계 | 중계 둘이 같이 돌지 않게(잡지 못하면 그 회차를 건너뜀) |
| `relay_beat.json` | 늘 도는 중계(웹 서버, `orch relay`) | `{"at", "pid"}`. 한 바퀴마다 고쳐 쓴다. `orch relay --once` 는 쓰지 않는다. `orch wait` 가 중계가 도는지(`at` 이 `relay_interval` 의 3배, 적어도 10초 안) 본다 |
| `ssh/` | 웹 수집기 | ssh 제어 소켓 |

`archive/<run_id>/` 에는 실행 폴더에서 `raw.jsonl` 을 뺀 전부와 `archived_at` 을 더한 `meta.json` 을 둔다.

## 9. 웹 서버(지휘 서버 `127.0.0.1:8070`, 유닛 `orch-web.service`)

| 경로 | 내용 |
|---|---|
| `GET /` | 관제 화면(`web/static/index.html`, 자원은 `/static/…`). 위에 "사람이 볼 차례" 띠, 일 묶음 칩, 세로 나무, 오른쪽 여백의 연결선 |
| `GET /v2`, `/v2/` | 302 로 `/` 에 돌린다(예전 시안 주소) |
| `GET /api/state` | 전체 상태 |
| `GET /api/stream` | SSE. `event: state` 로 `/api/state` 와 같은 내용을, 내용이 바뀔 때만 보낸다. 15초마다 주석 줄로 연결 유지 |
| `GET /api/run?server=<키>&id=<run_id>` | 세션 펼침용. `orch-agent run` 결과 그대로. 보관본이면 `archive/` 에서 읽고 `"archived": true` 를 더한다 |

```json
{
  "ts": "...",
  "orchestrator": {"state": "working", "current": "...", "last_activity_at": "..."},
  "needs_human": [{"server": "gpu-b", "run_id": "...", "name": "...", "ts": "...", "kind": "permission", "text": "..."}],
  "tasks": [],
  "servers": [{"key": "gpu-b", "label": "gpu-b", "reachable": true, "last_seen": "...",
               "claude_version": "...", "resources": {}, "runs": []}],
  "archived": [{"id": "...", "server": "...", "name": "...", "task": "...", "kind": "work", "state": "done", "ended_at": "..."}]
}
```

위 예시에 더해 다음 필드가 있다.

| 위치 | 필드 | 뜻 |
|---|---|---|
| 최상위 | `mode`, `interval` | `live` 또는 `fixture`, 수집 간격(초) |
| `servers[]` | `agent` | `ok`, `missing`(도구 미배포), `error`(응답 오류), `unknown`(아직 못 받음) |
| `servers[]` | `error`, `local`, `agent_version` | 마지막 실패 문구, 지휘 서버(로컬) 여부, `orch-agent` 판 |
| `needs_human[]` | `state` | 그 세션의 상태 |
| `archived[]` | `model`, `effort`, `started_at`, `archived_at` | 걸린 시간 표시용 |
| `servers[].runs[]` | `desc` | 세션 설명 한 줄. `meta.desc`, 없으면 수집기가 `orch-agent run` 으로 지시서를 한 번 받아 첫 제목에서 뽑아 기억해 둔 값, 그것도 못 받았으면 빈 문자열 |
| `servers[].runs[]`, `archived[]` | `task_title`, `project` | 세션이 속한 과제 제목과 일 묶음. 과제는 `meta.task` 로 찾고 없으면 `tasks[].runs` 에 그 세션이 든 과제. 없으면 빈 문자열 |
| `archived[]` | `desc`, `review_of` | 보관본의 설명(없으면 보관된 `brief.md` 첫 제목), 검토 대상 |
| `servers[].runs[]`, `archived[]` | `stage`, `stage_since`, `bounces`, `stage_guessed`, `stages`, `verdict` | 5절의 단계. `stages` 는 그 세션 종류의 단계 이름 목록(작업 여섯, 검토 셋). 검토와 수용은 수집기가 정한다. `verdict` 는 검토 세션이면 자기 보고서의 판정, 작업 세션이면 수용일 때 "통과", 반려된 검토 단계일 때 "반려", 그 밖에는 빈 문자열. 단계를 모르면 `stage` 는 `null` |
| `servers[].runs[]` | `reviews` | 작업 세션을 대상으로 한 검토 세션 id 목록(살아 있는 것과 보관본, 시작 순서) |
| `servers[].runs[]`, `archived[]` | `links` | 이 세션이 다른 세션과 이어진 것(아래). 수집기가 `state/messages.jsonl` 과 `state/loops.json` 으로 만든다(`orchlib/messages.py` 의 `build_links`, 두 파일이 바뀔 때만 다시 읽음). 기록에 그 세션이 없으면 필드를 두지 않는다. 필드가 없거나 빈 목록이면 화면은 통신 표시를 아무것도 그리지 않는다. 픽스처 모드는 그 폴더의 `state-files/` 에서 같은 방식으로 만든다 |
| 최상위 | `projects` | 일 묶음 요약. `tasks` 에 처음 나온 순서로 `[{"name", "tasks", "todo", "doing", "done", "hold", "live", "waiting", "runs"}]`. `tasks` 와 상태별 수는 그 묶음의 과제 수, `runs` 는 지금 보이는 세션 수, `live` 는 그 가운데 시작 중이거나 실행 중, `waiting` 은 사람 확인 대기. 묶음 없는 과제와 세션은 들어가지 않는다 |

웹 서버는 진짜 모드에서 세션 간 메시지 중계(13절)도 같은 간격으로 돌린다(`--no-relay` 나 `ORCH_WEB_RELAY=0` 이면 끔, 픽스처 모드와 `make_server` 기본값은 끔).

수집기는 서버마다 SSH 연결 하나를 재사용해(ControlMaster) 3초에 한 번 `~/.orch/bin/orch-agent snapshot` 을 부른다. 로컬 서버는 ssh 없이 직접 부른다. 서버가 닿지 않으면 `reachable: false` 로 두고 마지막 값을 유지한다. 받은 세션의 `needs_human` 은 `state/human.jsonl` 에 덧붙인다(8절, 픽스처 모드에서는 쓰지 않음). 화면은 보기 전용이다.

**`links` 한 항목(세션 하나의 입장에서).**

```json
{"peer": "cuda-probe-77e2", "peer_name": "cuda-probe", "peer_server": "gpu-a",
 "kind": "msg", "rounds": 2, "max_rounds": null, "state": "open",
 "last_dir": "in", "last_ts": "...", "last_text": "torch 2.9 와 cu128 로 맞춰 두었음"}
```

| 필드 | 뜻 |
|---|---|
| `peer`, `peer_name`, `peer_server` | 상대 `run_id`, 이름, 서버 키 |
| `kind` | `review_loop`(작성과 검토 왕복, `orch review --loop`), `msg`(그 밖의 주고받기) |
| `rounds` | `review_loop` 는 지금 몇 번째 왕복인지(검토 판정 하나가 한 번, `loops.json` 의 `round`). `msg` 는 이 쌍이 주고받아 전달된 메시지 수를 2로 나눠 올린 값(최소 1). 오케스트레이터와 하네스 알림은 세지 않고, 왕복 중인 쌍의 `orch-msg` 는 `review_loop` 링크에 묻힌다 |
| `max_rounds` | `review_loop` 의 한도(`--rounds`). `msg` 는 `null` 또는 한 쌍 한도 |
| `state` | `open`(진행 중), `passed`(왕복이 통과로 끝남), `stopped`(한도를 넘어 사람 확인으로 감). `msg` 는 늘 `open` |
| `last_dir` | 마지막 메시지 방향. 이 세션 입장에서 `out` 보냄, `in` 받음 |
| `last_ts`, `last_text` | 마지막 메시지 시각과 첫 줄(200자 이내). 왕복의 첫 검토가 도는 중이라 메시지가 아직 없으면 왕복 시작 시각과 "검토 시작", 방향은 작성이 검토에게 |

화면 규칙: `review_loop` 이고 상대가 트리에서 바로 아래(검토 세션) 마디면 마디에 "검토 왕복 N/M" 을, 그 밖의 `msg` 는 "주고받음 N회" 를 상대 이름(다른 서버면 서버 키), 방향 화살표(→ 보냄, ← 받음), 마지막 말과 함께 한 줄로 쓴다. 닫힌 연결은 "닫힘" 으로 옅게 둔다. 열린 연결과 검토 관계는 두 마디가 모두 보이면 오른쪽 여백에 연결선(검토 왕복, 주고받기, 검토를 선 모양으로 구분)을 그어 잇는다. 펼친 마디의 최근 활동에는 `msg` 줄이 다른 줄과 시각 순서로 섞여 "보냄"/"받음" 으로 보인다.

## 10. `orch` 명령

README 의 명령 표를 따른다. 덧붙이는 약속은 다음과 같다.

| 명령 | 약속 |
|---|---|
| `orch deploy [서버]` | `remote/` 를 각 서버 `~/.orch/` 에 복사한다(`bin/orch-run`, `bin/orch-agent`, `hooks/`, `server.json`). 다른 곳은 건드리지 않는다 |
| `orch spawn <서버> <이름> --brief <파일> [--agent agy\|claude] [--desc 한 줄] [--task ID] [--cwd 경로] [--gpu] [--verify 파일] [--model 모델] [--effort 수준] [--sandbox \| --no-sandbox]` | 실행 폴더를 만들고 실행기를 떼어서 띄운 뒤 `run_id` 한 줄만 찍고 바로 돌아온다. 기본 실행기와 모델은 `config/agent.json`(기본 `agy`, `gemini-4-carbon-medium`) |
| `orch review <id> [--server 키] [--agent agy\|claude] [--model 모델] [--effort 수준] [--sandbox \| --no-sandbox] [--loop [--rounds N]]` | `templates/review-brief.md` 를 채워 검토 세션을 띄운다. 기본 실행기와 모델은 `spawn` 과 같이 `config/agent.json` 을 따른다. `desc` 는 "<대상 이름> 결과 검토". `--loop` 면 지시서 끝에 "왕복 검토" 절을 붙이고 `state/loops.json` 에 왕복을 연다(13절). `--rounds` 기본은 `config/messaging.json` 의 `review_rounds`, `--loop` 없이 주면 종료 코드 2 |
| `orch send <id> "…"` | `orch-run deliver`(`from: orchestrator`, 머리말 없음)로 넣고 `state/messages.jsonl` 에 `kind: orchestrator` 로 남긴다 |
| `orch ack <id> [--all]` | 사람 확인을 손으로 비운다(`orch-run ack`). 기본은 권한 거부만, `--all` 은 질문과 막힘까지. 남은 것이 없으면 `state/human.jsonl` 의 그 세션 것에 `resolved_at` |
| `orch msgs [id] [-n N] [--full]` | `state/messages.jsonl` 에서 그 세션이 보내거나 받은 것(없으면 전부)과 열린 왕복. `--json` 은 `{"messages", "loops"}` |
| `orch relay [--once] [--interval 초]` | 중계를 손으로 돌린다. 평소에는 웹 서버가 돌린다 |
| `orch task add <번호> <제목> [--project 묶음]`, `orch task set <번호> [--project 묶음]` | 과제의 일 묶음을 정한다. `set --project ""` 는 묶음을 뗀다 |
| `orch wait <id>... [--timeout 초]` | 모두 끝나거나(완료, 실패, 사람 확인 대기, 멈춤) 시간 한도(기본 3000초, 0 이면 없음)가 될 때까지 아무것도 찍지 않는다. 그 뒤 한 번만 상태 표(세션, 서버, 상태, 경과, 지금)와 사람 확인 줄, 끝난 세션의 `result.md` 앞부분을 낸다. 매번 모든 대상을 다시 보고, 모두 끝난 것이 두 번 잇달아 보여야 돌아온다. 중계가 돌고 있으면(`relay_beat.json`) 대상에게 갈 outbox 메시지가 남았거나 대상이 든 검토 왕복이 열려 있어도 기다린다 |
| `orch rm <id>` | 실행 중이면 거절한다. 보관한 뒤 원격 실행 폴더를 지운다 |
| 모든 명령 | `--json` 을 주면 JSON 으로 낸다. 실패는 0 이 아닌 종료 코드 |

종료 코드.

| 코드 | 뜻 |
|---|---|
| 0 | 성공. `orch wait` 는 모두 `done` |
| 1 | 그 밖의 실패. `orch wait` 는 `done` 이 아닌 것이 있음 |
| 2 | 잘못된 입력, 없는 세션, `--gpu` 와 `--sandbox` 를 같이 줌 |
| 3 | `orch wait` 시간 초과 |
| 4 | 그 서버에 gpu 세션이 이미 돎 |
| 5 | `orch rm` 이 실행 중인 세션을 거절 |
| 6 | 채운 `settings.json` 이 그 서버의 `claude` 에 읽히지 않거나, `agy` 세션을 띄울 서버에 `agy` 가 설치되어 있지 않아 띄우지 않음 |

**샌드박스.** 실제로 쓸 값은 다음 순서로 정해 `meta.json` 의 `sandbox` 에 적는다. `--no-sandbox` 나 `--gpu` 면 끔(샌드박스 안에서는 GPU 장치가 보이지 않는다), `--sandbox` 면 켬, 아니면 `config/servers.json` 의 그 서버 `sandbox`. `claude` 는 끄면 `templates/worker-settings.nosandbox.json`, 켜면 `templates/worker-settings.json` 을 채우고, `agy` 는 켜면 `--sandbox` 플래그를 넘긴다.

**설정 양식의 자리표시.** `orch-run spawn` 이 그 서버에서 `settings.json` 과 `rules.md` 를 채운다. JSON 안에서는 문자열로 이스케이프해서 넣는다.

| 자리표시 | 값 |
|---|---|
| `{{HOME}}` | 그 서버의 홈 폴더 절대 경로. 훅 명령 경로에 쓴다 |
| `{{CWD}}` | `meta.json` 의 `cwd` 절대 경로 |
| `{{RUN_DIR}}` | 실행 폴더 절대 경로 |
| `{{SERVER}}` | 서버 키 |
| `{{RUN_ID}}`, `{{ORCH_HOME}}` | 세션 id, `~/.orch` 절대 경로 |

**설정이 읽히는지 확인.** `claude -p` 는 검증에 실패한 설정 파일을 경고 없이 버린다. 그래서 `orch-run spawn` 은 실행기를 띄우기 전에 채운 파일로 `claude --settings <파일> auto-mode config` 를 돌려, 파일의 `autoMode.hard_deny` 문장(`$defaults` 말고)이 출력의 `hard_deny` 에 모두 들어 있는지 본다. 하나라도 빠지거나, 파일에 그런 문장이 없거나, 명령이 실패하면 실행 폴더를 지우고 종료 코드 6 으로 끝난다. 이 명령은 0.5초쯤 걸리고 `~/.claude/settings.json` 을 바꾸지 않는다(세 서버에서 전후 `sha256sum` 으로 확인).

**검토 양식.** `templates/review-brief.md` 의 자리표시는 `{{RUN_ID}}`(대상 세션), `{{CWD}}`(대상의 작업 폴더), `{{BRIEF}}`(원래 지시서), `{{RESULT}}`(대상의 `result.md`), `{{DIFF}}`(`orch-run diff` 결과) 다섯 개다. 한 번에 바꾸므로 채운 내용 안의 `{{...}}` 는 그대로 남는다. 양식의 `<!-- -->` 주석은 채울 때 지운다.

**실행기의 `claude` 옵션.** `claude -p --model <모델> --effort <effort> --permission-mode auto --permission-prompts none --output-format stream-json --verbose --include-hook-events -n orch-<run_id> --settings <실행 폴더>/settings.json --append-system-prompt <rules.md>` 에 처음이면 `--session-id <uuid>`, 이어서면 `--resume <uuid>` 를 붙인다. 지시서는 표준 입력으로 넣는다. 작업 폴더는 `meta.json` 의 `cwd`, 환경 변수는 3절의 셋을 더하고 `TMUX`, `TMUX_PANE`, `CLAUDECODE` 등을 뺀다.

**실행기의 `agy` 옵션.** `agy --model <모델> --output-format stream-json --input-format stream-json --dangerously-skip-permissions` 에 `meta.json` 의 `sandbox` 가 참이면 `--sandbox` 를, 이어서 실행할 때만 `--conversation <conversation_id>` 를 붙인다(`--effort` 는 모델 ID 에 수준이 들어 있으므로 넘기지 않는다). 프롬프트는 명령줄 인자(`ps`·`runner.json`)에 노출되지 않도록 표준 입력 파이프로 NDJSON 한 줄(`{"event": "user", "message": {"content": "<프롬프트>"}}`)을 넣어 넘긴다. 첫 실행 프롬프트에는 `rules.md`(`templates/worker-rules.md`), 실행 폴더 환경 경로(`ORCH_RUN_ID`, `ORCH_RUN_DIR`, `result.md` 경로), `brief.md` 를 차례대로 붙여 넘긴다. `runner.json` 은 파일 권한 `0600` 으로 쓴다.

## 11. 작업 세션 훅(`~/.orch/hooks/`)

| 파일 | 때 | 하는 일 |
|---|---|---|
| `stop_gate.py` | Stop | `$ORCH_RUN_DIR/result.md` 가 없거나 비었으면 종료 코드 2. `verify.sh` 가 있으면 돌려서 실패하면 출력 끝부분을 stderr 로 내고 종료 코드 2. 결과를 `status.json` 의 `verify` 에 적는다. 연속 횟수는 `.stop_gate_count` 에 세고 `stop_hook_active` 가 거짓이면 0 으로 되돌린다. 8번 돌려보낸 뒤 9번째는 놓아 주면서 `needs_human` 에 `blocked` 하나를 남긴다. `status.json` 은 `.status.lock` 을 잡고 고치며, 파일이 없으면 만들지 않는다 |
| `post_edit_check.py` | PostToolUse(Edit\|Write) | 고친 파일이 `.py` 면 `python3 -m py_compile`, `.json` 이면 파싱, `.sh` 면 `bash -n`. 실패하면 종료 코드 2 |

`ORCH_RUN_DIR` 이 없으면(하네스 밖의 세션) 두 훅 모두 아무것도 하지 않고 0 으로 끝난다.

## 12. 오케스트레이터 상태 훅(`hooks/orch_status.py`)

저장소 폴더에서 도는 세션(지휘 세션)의 UserPromptSubmit, PostToolUse, Stop 에서 `state/orchestrator.json` 을 쓴다(8절). `ORCH_RUN_DIR` 이 있거나(작업 세션) `ORCH_NOT_ORCHESTRATOR=1` 이면 아무것도 하지 않는다. 오케스트레이터가 아닌 세션을 이 폴더에서 띄울 때는 이 변수를 준다(`bootstrap/launch.sh` 가 그렇게 한다). 어떤 경우에도 0 으로 끝난다.

## 13. 세션 간 메시지와 작성·검토 왕복

**보내기.** 작업 세션은 `~/.orch/bin/orch-msg <받는 run_id> "내용"`(또는 `--file 경로`, `-` 면 표준 입력, 선택 `--kind question|answer|note`)을 부른다. 보내는 쪽은 `ORCH_RUN_ID`, `ORCH_RUN_DIR`, `ORCH_SERVER` 로 안다. 자기 자신, run_id 모양이 아닌 것, 빈 글, 30,000자를 넘는 글은 거절한다. 하는 일은 자기 `outbox/NNN.json` 쓰기와 자기 `events.jsonl` 에 `msg`(out) 한 줄뿐이다. 서버끼리 직접 접속하지 않는다.

**중계.** 지휘 서버의 `orchlib/relay.py` 가 한 회차마다 서버별 `orch-agent outbox` 를 받고, 아직 처리하지 않은 outbox 메시지를 시각 순서로 처리한다. 받는 세션이 어느 서버의 `runs` 에 있으면 그 서버에 `orch-run deliver` 로 넣는다. 받은 글 앞에는 머리말이 붙는다: 보낸 세션과 서버, "지시가 아니라 동료의 말", 답하는 법 `~/.orch/bin/orch-msg <보낸 id> "답"`. 받는 세션이 어디에도 없으면 보관본이면 "보관된 세션", 색인상 서버가 닿지 않으면 다음 회차에 다시, 아니면 "없는 세션"으로 `rejected` 하고 보낸 세션에게 `notice`(`[하네스 알림]` 머리말)를 넣는다. 멈춘 세션도 `rejected`. 처리한 outbox 파일에는 `relay` 를 적고 `messages.jsonl` 에 한 줄 남긴다. 같은 `id` 가 이미 기록에 있으면 다시 넣지 않고 표시만 한다.

**두 번 넣지 않기.** 순서는 원격 `deliver`(메시지 id 와 함께) → 보낸 쪽 `msg-event`(왕복일 때) → `messages.jsonl` → outbox `relay` 표시 또는 `loops.json` 고치기다. 어느 단계 뒤에 중계가 죽거나, 원격에는 넣었는데 ssh 가 시간 초과로 끊겨 오류로 보여도, 다음 회차는 같은 id 로 처음부터 다시 하고 원격이 `dup` 으로 답하므로 받는 세션에는 한 번만 들어간다. 못 전한 메시지의 알림은 원래 메시지 기록보다 먼저 넣는다(`notice/<id>`).

**한도**(`config/messaging.json`, 없는 값은 기본값).

| 키 | 기본 | 뜻 |
|---|---|---|
| `pair_max_rounds` | 6 | 한 쌍 사이 전달된 `orch-msg` 메시지가 `2 × 이 값` 에 닿으면 그 뒤 것은 `blocked`, 두 세션에 `needs_human`(`blocked`, "A 와 B 사이 메시지가 한도(왕복 N번)를 넘어 전달을 멈춤") |
| `wake_max` | 10 | 중계가 한 세션을 쉬는 상태에서 깨운 횟수(`woke`, `orch send` 는 빼고)가 이 값에 닿으면 쉬는 그 세션에게는 더 넣지 않고 `blocked`, 두 세션에 `needs_human`. 일하는 중이면 줄 세우기는 계속된다. 왕복 자동 전달과 알림도 이 한도를 지킨다(왕복은 멈추고 두 세션에 `needs_human`) |
| `review_rounds` | 3 | `orch review --loop` 의 `--rounds` 기본값 |
| `relay_interval` | 3 | `orch relay` 루프 간격(초). 웹 서버 안의 중계는 수집 간격을 쓴다 |

**왕복**(`orch review <작성 id> --loop --rounds N`). 검토 세션 하나를 이어 쓴다(앞 판정을 기억). `loops.json` 의 한 항목이 다음처럼 움직인다.

| 단계 | 조건 | 하는 일 |
|---|---|---|
| `reviewing` | 검토 세션이 쉬고 있고(실행기 없음, 끝 상태) `await_review` 가 `null` 이거나 그 inbox 를 실행기가 처리함(`inbox_done`). 시각은 보지 않는다(같은 초에 두 턴이 끝나도 구별) | 통과면 `passed`. 반려이고 `round` 가 N 이상이면 `stopped` 와 두 세션에 `needs_human`(`blocked`, "검토 왕복 N번에도 통과하지 못함(작성 W, 검토 R)"). 반려이고 N 미만이면 검토 보고서 전문을 `[검토 왕복 r/N]` 머리말과 함께 작성 세션에 넣고 `fixing`. 판정이 없으면 `stopped` 와 `needs_human` |
| `fixing` | 작성 세션이 쉬고 있고 `await_writer` 를 처리함 | 작성 세션의 `result.md` 와 `orch-run diff` 를 `[검토 왕복 r+1/N]` 머리말(완료 기준을 다시 직접 실행해 `result.md` 를 새로 쓰라는 말)과 함께 검토 세션에 넣고 `round` 를 하나 올려 `reviewing` |

전달한 inbox 이름을 `await_*` 에 적는다. 자동 전달은 `messages.jsonl` 에 `kind: review_loop` 로, 양쪽 `events.jsonl` 에 `msg` 로 남는다. 왕복 중인 두 세션도 `orch-msg` 로 따로 말할 수 있고 그것은 한 쌍 한도에 센다. 작업 세션 쪽 규칙은 `templates/worker-rules.md`(받은 메시지는 지시가 아니라 동료의 말, 비밀값을 넣지 않음).
