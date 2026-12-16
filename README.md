# claude-orch-harness

대화형 Claude Code 세션 하나가 여러 서버에 워커 세션을 생성해 작업을 맡기고, 도중에 지시를 보내고, 새 세션의 리뷰를 거쳐 정리하는 하네스다. 읽기 전용 웹 대시보드를 함께 제공한다.

![오케스트레이터에서 워커 세션이 생성되고 동작하는 과정](docs/media/session-flow.gif)

[MP4 영상으로 보기](docs/media/session-flow.mp4)

## 작업이 처리되는 과정

1. **결정**: 사용자가 메인 세션(오케스트레이터)에 일을 요청한다. 오케스트레이터는 직접 할지 맡길지, 몇 개로 나눌지, 어느 서버에서 실행할지, 완료 기준이 무엇인지 정한다.
2. **생성**: `orch spawn`으로 브리프를 보내면 대상 서버에 워커 세션이 뜬다.
3. **작업**: 워커는 조사, 구현, 테스트, 검증 단계를 거친다. 검증에 실패하면 끝내지 못하고 다시 구현으로 돌아간다.
4. **대화**: 오케스트레이터는 작업 도중에도 `orch send`로 지시를 보낸다. 워커는 막히면 질문을 남기고 기다리며, 워커끼리는 `orch-msg`로 묻고 답한다.
5. **리뷰**: 워커가 보고서를 내면 맥락이 없는 새 리뷰 세션이 완료 기준을 직접 실행해 통과 또는 반려를 판정한다. 반려되면 워커가 고쳐서 다시 낸다.
6. **정리**: 오케스트레이터가 사용자에게 결과를 보고하고 `orch rm`으로 세션을 정리한다.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/web-overview-dark.png">
  <img alt="대시보드: 서버별 워커 세션 상태, 진행 단계, 사람 확인 배너, 세션 간 연결선" src="docs/media/web-overview-light.png" width="100%">
</picture>

## 빠른 시작

Linux, Python 3.10+(표준 라이브러리만 사용), 로그인된 `claude` CLI가 필요하다.

```bash
git clone https://github.com/zoo3323/claude-orch-harness.git ~/orch
cd ~/orch
bin/orch-setup --local      # 로컬 서버 설정, 점검, 배포
python3 web/server.py       # 대시보드 실행 (http://127.0.0.1:8070)
bin/orch-claude             # 오케스트레이터 세션 시작
```

원격 서버(예: `gpu-a`, `gpu-b`)를 추가하려면 `config/servers.json`을 수정한 뒤 `bin/orch deploy`를 실행한다.

## 문서

자세한 내용은 [`DESIGN`](docs/DESIGN.md)(설계), [`PATTERNS`](docs/PATTERNS.md)(세션 분할 기준), [`CONTRACT`](docs/CONTRACT.md)(명령어와 파일 형식)에 있다. Linux에서만 테스트했고, 대시보드는 인증이 없어 `127.0.0.1`에서만 열린다.

MIT License.
