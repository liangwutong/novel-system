# C01 本机基础服务

这套环境只处理专属自拟探针。部署、带写入的整备、只读现场检查三个入口分开运行。日常检查只调用最后一个。三套探针身份不能充当作品库业务身份，服务就绪也不授予任何作品用途、向量化或付费调用权限。

## 从空环境复建

以下命令从项目根执行，先按根目录 README 复建 U01 工具链。适用已启用硬件虚拟化的 Apple Silicon macOS。留出至少 10 GiB 空闲，虚机分配 2 核、2 GiB 内存和 10 GiB 稀疏盘。首次获取工具、虚机、依赖和镜像需要访问公开软件源。清单不含用户身份和业务数据。运行时目录是已忽略的 `.local/deploy`。

**1. 准备独立工具。** [Lima 官方发行包](https://github.com/lima-vm/lima/releases/tag/v2.3.1)只解出本机所需文件。包摘要与官方 SHA256SUMS 已交叉核对。以下脚本仅供新目录运行，保留同一终端的变量。

```sh
set -eu
umask 077
. scripts/env.sh
site="$PWD/.local/deploy"
mkdir -p "$site/home" "$site/lima" "$site/tools" "$PWD/.local/downloads"
archive="$PWD/.local/downloads/lima-2.3.1-Darwin-arm64.tar.gz"
curl -q --proto '=https' --proto-redir '=https' -fsSL \
  https://github.com/lima-vm/lima/releases/download/v2.3.1/lima-2.3.1-Darwin-arm64.tar.gz \
  -o "$archive"
printf '%s  %s\n' 79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1 \
  "$archive" | LC_ALL=C /usr/bin/shasum -a 256 -c -
/usr/bin/tar -xzf "$archive" --no-same-owner --no-same-permissions -C "$site/tools" \
  ./bin/limactl ./bin/lima ./share/lima/lima-guestagent.Linux-aarch64.gz \
  ./share/lima/templates ./share/doc/lima/LICENSE ./share/doc/lima/VERSION
uv venv --offline --python "$PWD/.venv/bin/python" "$site/venv"
uv pip install --python "$site/venv/bin/python" --only-binary :all: -r ops/site/versions.txt
c01_local() {
  /usr/bin/env -i HOME="$site/home" LIMA_HOME="$site/lima" TMPDIR="$PWD/.local/tmp" \
    PATH="$site/tools/bin:/usr/bin:/bin:/usr/sbin:/sbin" "$@"
}
c01_local limactl --version
```

**2. 启动专属虚机，预取两个固定镜像。** Ubuntu 与无根 nerdctl 的 URL 和摘要锁在 `c01.yaml`，Linux ARM64 镜像摘要锁在 `images.lock.toml`。如果固定资源已下架，应核验替代资源及摘要并重验。禁止自动退到浮动标签。

```sh
c01_local limactl validate ops/site/c01.yaml
c01_local limactl start --tty=false --name=c01 --mount-none --timeout=12m ops/site/c01.yaml
c01_local "$site/venv/bin/python" -E -s -B - <<'PY'
from ops.site.deploy import LOCK, guest
for service in ("database", "objects"):
    guest("nerdctl", "pull", "--platform=" + LOCK["platform"], LOCK[service]["image"], timeout=600)
PY
c01_local limactl shell --workdir=/tmp c01 nerdctl images --digests --no-trunc
```

**3. 仅在维护窗口初始化及验收。** 虚机使用普通用户的 containerd。部署核镜像清单摘要，创建专用具名卷，禁用额外拉取和构建。虚机不挂载宿主目录。两个专属无根网络保留端口映射，去掉默认出站路由和对外地址转换。仅允许 PostgreSQL 的 `127.0.0.1:55432` 与 S3 的 `127.0.0.1:53900` 两个业务回环端口。Garage RPC 只在容器内使用。Lima 自有控制通道不属于应用或离线测试的端口白名单。

```sh
c01_local "$site/venv/bin/python" -E -s -B -m ops.site.deploy
c01_local limactl shell --workdir=/tmp c01 nerdctl ps --format '{{.Names}} {{.Ports}} {{.Status}}'
c01_local limactl shell --workdir=/tmp c01 nerdctl exec -u postgres c01-db pg_isready -d probe
c01_local "$site/venv/bin/python" -E -s -B -m ops.site.prepare
```

等两服务就绪再执行最后一行。整备只用 `probe` 库、`c01_probe` 表与 `c01-probe` 桶。它会更新临时密码，进行写入、拒写和真实撤权，随后停止并重启两个容器。不要与依赖这些服务的测试并行。失败时保留卷并检查脱敏错误类、权限、磁盘和启动状态。服务恢复后完整重跑验收。日常停止和恢复虚机使用 `c01_local limactl stop c01` 与 `c01_local limactl start c01`，容器未启动时再运行部署入口。未核准不得删除旧卷。

## 只读复验

```sh
.venv/bin/python -B -m ops.site.access
```

现场子进程只检查运行镜像、网络、版本、授权、已存自拟内容及撤权结果。凭据保存在私有卷和 `.local/deploy/private`，目录权限为 0700，临时身份文件权限为 0600。请勿分享凭据、容器完整配置、原始日志和虚机目录。
