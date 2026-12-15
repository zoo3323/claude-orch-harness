"""서버에서 orch-run, orch-agent 를 부르는 길. 지휘 서버(로컬)는 직접, 나머지는 ssh(ControlMaster)."""
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile

from . import config


class RemoteError(Exception):
    def __init__(self, server, msg, code=1):
        super().__init__("%s: %s" % (server, msg))
        self.server = server
        self.msg = msg
        self.code = code


def control_dir():
    d = os.environ.get("ORCH_SSH_CONTROL_DIR") or "/tmp/orch-ssh-%d" % os.getuid()
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def ssh_base(host, connect_timeout=5):
    return [os.environ.get("ORCH_SSH") or "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=%d" % connect_timeout,
            "-o", "ControlMaster=auto",
            "-o", "ControlPath=%s/%%C" % control_dir(),
            "-o", "ControlPersist=600",
            "-o", "ServerAliveInterval=15",
            host]


class Server:
    def __init__(self, conf):
        self.key = conf["key"]
        self.label = conf.get("label") or self.key
        self.ssh = conf.get("ssh")
        # 샌드박스가 그 서버에서 실제로 도는지. 없으면 거짓(지금 세 서버 모두 socat 이 없다)
        self.sandbox = conf.get("sandbox") is True

    @property
    def local(self):
        return not self.ssh

    def _exec(self, argv_local, shell_remote, data=None, timeout=60):
        if self.local:
            env = dict(os.environ)
            env["ORCH_HOME"] = config.local_home()
            cmd = argv_local
        else:
            env = None
            cmd = ssh_base(self.ssh) + [shell_remote]
        try:
            p = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            raise RemoteError(self.key, "시간 초과(%d초)" % timeout, 124)
        except OSError as e:
            raise RemoteError(self.key, str(e), 127)
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")

    def tool(self, name, args, data=None, timeout=60, check=True):
        """~/.orch/bin/<name> <args> 를 부른다. (종료 코드, 표준 출력 바이트, 표준 오류)."""
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        local_argv = [py, os.path.join(config.local_home(), "bin", name)] + list(args)
        remote = 'export PATH="$HOME/.local/bin:$PATH"; exec python3 "$HOME/.orch/bin/%s" %s' % (
            name, " ".join(shlex.quote(a) for a in args))
        code, out, err = self._exec(local_argv, remote, data=data, timeout=timeout)
        if check and code != 0:
            msg = err.strip().splitlines()[-1] if err.strip() else "종료 코드 %d" % code
            if code == 255 and not self.local:
                msg = "접속 실패: " + msg
            raise RemoteError(self.key, msg, code)
        return code, out, err

    def tool_json(self, name, args, data=None, timeout=60):
        _, out, _ = self.tool(name, args, data=data, timeout=timeout)
        try:
            return json.loads(out.decode("utf-8"))
        except ValueError:
            raise RemoteError(self.key, "JSON 이 아닌 출력: %r" % out[:200])

    def shell(self, script, timeout=20):
        """짧은 셸 명령(접속 확인용)."""
        return self._exec(["bash", "-c", script], script, timeout=timeout)

    def put_tree(self, tar_bytes, timeout=120):
        """tar(gz) 를 서버의 ~/.orch 에 푼다."""
        if self.local:
            home = config.local_home()
            os.makedirs(home, exist_ok=True)
            with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as tf:
                tf.extractall(home)
            return
        code, _, err = self._exec(None, 'mkdir -p "$HOME/.orch" && tar -xzf - -C "$HOME/.orch"',
                                  data=tar_bytes, timeout=timeout)
        if code != 0:
            raise RemoteError(self.key, "배포 실패: " + err.strip()[-300:], code)


def servers():
    return [Server(s) for s in config.load_servers()]


def server(key):
    try:
        return Server(config.get_server(key))
    except KeyError:
        raise RemoteError(key, "모르는 서버. 있는 것: %s" % ", ".join(config.server_keys()), 2)
