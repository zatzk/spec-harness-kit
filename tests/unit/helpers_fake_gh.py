#!/usr/bin/env python3
"""Offline fake-gh helper for unit/integration tests without touching GitHub."""

import json
import os
from pathlib import Path
import stat


def install_fake_gh(bin_dir: Path, responses: dict[str, object]) -> Path:
    """Create an executable `gh` stub in `bin_dir` returning JSON for matching subcommands."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    db_file = bin_dir / "fake_gh_responses.json"
    db_file.write_text(json.dumps(responses), encoding="utf-8")
    gh_path = bin_dir / "gh"
    gh_path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"db = json.loads(open({str(db_file)!r}).read())\n"
        "key = ' '.join(sys.argv[1:])\n"
        "for pat, val in db.items():\n"
        "    if pat in key:\n"
        "        print(json.dumps(val) if not isinstance(val, str) else val)\n"
        "        sys.exit(0)\n"
        "sys.stderr.write(f'fake-gh: no mock for {key}\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IEXEC)
    return gh_path


def env_with_fake_gh(bin_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base_env or os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    return env
