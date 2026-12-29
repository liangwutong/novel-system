"""Bootstrap only the pinned uv executable from a hash-checked PyPI wheel."""

import hashlib
import platform
import subprocess
from pathlib import Path
from zipfile import ZipFile

WHEELS = {
    ("Darwin", "arm64"): (
        "11/e6/4aa347863e6dfd61e834e529ea8b0d16e357cc798ced8af406cc13cb1f35/"
        "uv-0.13.15-py3-none-macosx_11_0_arm64.whl",
        "ad07db18d9b73584fdd080232756121175c8444f09a1c2198c5652f5ff28a796",
    ),
    ("Linux", "x86_64"): (
        "3c/02/3b4eb5ec9e7fa1dc7d195a09e46dbc828ba671f728d7fe257ae6ec77c7b5/"
        "uv-0.13.15-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        "58264a947daa2a6da71cd7d63542c0cb3369e70aec905fa13d936d7c67c93b28",
    ),
}


def install():
    target = platform.system(), platform.machine()
    if target not in WHEELS:
        raise SystemExit("未登记该平台的 uv 安装包，请先核对发行包和摘要。")
    path, expected = WHEELS[target]
    local = Path(__file__).resolve().parents[1] / ".local"
    wheel = local / "downloads" / Path(path).name
    wheel.parent.mkdir(parents=True, exist_ok=True)
    if not wheel.is_file():
        download = wheel.with_suffix(".part")
        subprocess.run(
            [
                "curl",
                "-q",
                "--fail",
                "--retry",
                "2",
                "--silent",
                "--show-error",
                "--max-time",
                "150",
                "-o",
                str(download),
                "https://files.pythonhosted.org/packages/" + path,
            ],
            check=True,
        )
        if hashlib.sha256(download.read_bytes()).hexdigest() != expected:
            raise SystemExit("下载的 uv 校验失败。")
        download.replace(wheel)
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
        raise SystemExit("uv 缓存校验失败。")
    with ZipFile(wheel) as archive:
        (name,) = [p for p in archive.namelist() if p.endswith(".data/scripts/uv")]
        data = archive.read(name)
    binary = local / "bin" / "uv"
    binary.parent.mkdir(parents=True, exist_ok=True)
    tmp = binary.with_suffix(".new")
    tmp.write_bytes(data)
    tmp.chmod(0o755)
    tmp.replace(binary)


if __name__ == "__main__":
    install()
