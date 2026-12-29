"""C01 现场工具。静态清单随代码，运行环境和临时身份只在项目私有目录。"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / ".local/deploy"
ENV = {
    "HOME": str(BASE / "home"),
    "LIMA_HOME": str(BASE / "lima"),
    "TMPDIR": str(BASE.parent / "tmp"),
    "PATH": f"{BASE}/tools/bin:/usr/bin:/bin:/usr/sbin:/sbin",
}
