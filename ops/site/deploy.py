#!/usr/bin/env python3
"""本机 C01 受控试装。不读取全局环境；仅在新虚机里初始化具名卷。"""

import os
import secrets
import subprocess
import tomllib

from . import BASE, ENV, HERE

LOCK = tomllib.loads((HERE / "images.lock.toml").read_text())


def guest(*args, data="", timeout=45):
    cmd = [str(BASE / "tools/bin/limactl"), "shell", "--workdir=/tmp", "c01", *args]
    result = subprocess.run(
        cmd, input=data, env=ENV, capture_output=True, text=True, timeout=timeout
    )
    if result.returncode:
        # Do not expose arguments, service logs, SQL, or CLI replies here.
        raise RuntimeError("guest refused " + args[0] + " " + str(result.returncode))
    return result.stdout.strip()


def compose(*args):
    return guest(
        "sh",
        "-ec",
        'cd "$HOME/c01" && exec nerdctl compose -p c01 -f compose.yaml "$@"',
        "_",
        *args,
    )


def images():
    guest(
        "sh",
        "-ec",
        """
        test "$(id -u)" -gt 0
        test -z "$(findmnt -rn -t 9p,virtiofs,fuse.sshfs)"
        systemctl --user is-active --quiet containerd
        test -z "${http_proxy-}${https_proxy-}${HTTP_PROXY-}${HTTPS_PROXY-}${all_proxy-}${ALL_PROXY-}"
    """,
    )
    for name, service in (("database", "db"), ("objects", "s3")):
        digest = LOCK[name]["image"].split("@sha256:")[1]
        guest("nerdctl", "tag", digest, "localhost/c01-" + service + ":fixed")
        row = guest(
            "nerdctl",
            "image",
            "inspect",
            "--format",
            "{{.RepoDigests}}",
            "localhost/c01-" + service + ":fixed",
        )
        if "localhost/c01-" + service + "@sha256:" + digest not in row.strip("[]").split():
            raise RuntimeError("image mismatch " + service)


def init_volume(name, filename, contents, owner):
    guest("nerdctl", "volume", "create", name)
    guest(
        "nerdctl",
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "-i",
        "-v",
        name + ":/init",
        "localhost/c01-db:fixed",
        "sh",
        "-ec",
        'umask 077; if test -s "$1"; then cat >/dev/null; exit; fi; '
        'cat > "$1.new"; chown "$2" "$1.new"; chmod 400 "$1.new"; mv "$1.new" "$1"',
        "_",
        "/init/" + filename,
        owner,
        data=contents,
    )


def private_networks():
    # Rootless Compose drops "internal". Preserve loopback portmap, drop egress routes.
    guest(
        "python3",
        "-c",
        """
import json, pathlib, subprocess
for name in ("c01_pg","c01_s3"):
    path=pathlib.Path.home()/".config/cni/net.d/default"/f"nerdctl-{name}.conflist"
    if not path.exists():
        subprocess.run(["nerdctl","network","create",name],check=True)
    cfg=json.loads(path.read_text())
    if cfg["name"]!=name or path.is_symlink():
        raise RuntimeError("network name")
    bridge=cfg["plugins"][0]
    if bridge["type"]!="bridge" or not any(p["type"]=="portmap" for p in cfg["plugins"]):
        raise RuntimeError("network type")
    if bridge.get("ipMasq") or bridge["ipam"].get("routes"):
        active=json.loads(subprocess.check_output(["nerdctl","network","inspect","--mode","native",name]))
        if active[0].get("Containers"):
            raise RuntimeError("network busy")
        bridge.pop("ipMasq",None)
        bridge["ipam"].pop("routes",None)
        path.write_text(json.dumps(cfg))
""",
    )


def deploy():
    os.umask(0o077)
    images()
    private_networks()
    init_volume("c01-pginit", "password", secrets.token_hex(32), "999:999")
    init_volume(
        "c01-s3init",
        "garage.toml",
        f"""
metadata_dir = "/var/lib/garage/meta"
data_dir = "/var/lib/garage/data"
replication_factor = 1
rpc_bind_addr = "127.0.0.1:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret = "{secrets.token_hex(32)}"
[s3_api]
s3_region = "garage"
api_bind_addr = "0.0.0.0:3900"
""",
        "0:0",
    )
    guest(
        "sh",
        "-ec",
        'umask 077; mkdir -p "$HOME/c01"; cat > "$HOME/c01/compose.yaml"',
        data=(HERE / "compose.yaml").read_text(),
    )
    compose("up", "-d", "--pull", "never", "--no-build", "--no-recreate")
    print("compose requested: c01-db, c01-s3")


if __name__ == "__main__":
    deploy()
