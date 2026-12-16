"""Assets do frontend refeitos nos PRs do Dependabot para ``/frontend`` (docs/testing.md, #1073).

O Dependabot muda só ``frontend/package.json`` e ``frontend/package-lock.json``; os
assets gerados por ``npm run build`` em ``skeleton/web/static/skeleton/web/`` ficam
desatualizados e o job "CSS compilado e assets vendorizados" do CI reprova o PR. O
workflow ``dependabot-assets`` usa este script, só com a biblioteca padrão:

- ``collect OUT``: depois do build, no job sem permissão de escrita, copia para
  ``OUT/files/`` os arquivos da pasta de assets que o build mudou ou criou e grava em
  ``OUT/deleted.txt`` os que ele removeu (caminhos relativos à pasta).
- ``check-artifact DIR``: no job com o token, com o script da base, valida o artifact:
  só caminhos que o build gera (lista fechada de padrões), arquivos regulares, texto
  UTF-8 com LF, fontes WOFF2 de verdade e limites de tamanho.
- ``apply DIR ROOT``: copia os arquivos validados para ``ROOT/skeleton/web/static/
  skeleton/web/`` e remove os listados, sem seguir links.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

ASSETS = PurePosixPath("skeleton/web/static/skeleton/web")
DELETED = "deleted.txt"
FILES = "files"
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
WOFF2_MAGIC = b"wOF2"

_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?"
# Exatamente o que frontend/scripts/build.mjs grava (veja o cabeçalho dele).
ALLOWED = tuple(
    re.compile(pattern)
    for pattern in (
        r"site\.css",
        r"favicon\.svg",
        r"markdown_editor\.js",
        r"markdown_editor\.LICENSES\.txt",
        r"markdown_editor-[a-z0-9]+(?:-[a-z0-9]+)*-[A-Z0-9]{8}\.js",
        r"markdown_editor-image-worker\.js",  # The worker that reduces images (#1375), without a hash.
        r"vendor/VENDOR\.json",
        rf"vendor/flowbite-{_VERSION}/(?:flowbite\.min\.js|LICENSE\.md)",
        rf"vendor/ibm-plex-sans-{_VERSION}/(?:ibm-plex-sans-latin(?:-ext)?-wght-(?:normal|italic)\.woff2|LICENSE)",
    )
)


def allowed(name: str) -> bool:
    """Caminho relativo à pasta de assets que o build do frontend pode gerar."""
    return any(pattern.fullmatch(name) for pattern in ALLOWED)


def collect(out: Path, root: Path = Path(".")) -> int:
    """Copia para ``out`` o que o build mudou na pasta de assets e lista o que removeu."""
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", str(ASSETS)],
        cwd=root,
        capture_output=True,
        check=True,
    )
    changed: list[str] = []
    deleted: list[str] = []
    entries = result.stdout.decode("utf-8").split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            index += 1  # o caminho de origem vem no item seguinte; o build não renomeia
        relative = PurePosixPath(path).relative_to(ASSETS).as_posix()
        (deleted if "D" in status else changed).append(relative)
    files = out / FILES
    files.mkdir(parents=True, exist_ok=True)
    for relative in changed:
        target = files / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / ASSETS / relative, target)
    (out / DELETED).write_text("".join(f"{name}\n" for name in sorted(deleted)), encoding="utf-8", newline="\n")
    print(f"{len(changed)} arquivo(s) mudado(s), {len(deleted)} removido(s).")
    return 0


def _artifact_files(directory: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    problems: list[str] = []
    found: list[tuple[str, Path]] = []
    base = directory / FILES
    if not base.exists():  # só remoções: o upload-artifact não guarda pasta vazia
        return found, problems
    if not base.is_dir() or base.is_symlink():
        return found, [f"{FILES}: não é uma pasta"]
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base).as_posix()
        if path.is_symlink():
            problems.append(f"{relative}: link simbólico")
        elif path.is_dir():
            continue
        elif not path.is_file():
            problems.append(f"{relative}: não é um arquivo regular")
        else:
            found.append((relative, path))
    return found, problems


def _content_problems(name: str, data: bytes) -> list[str]:
    if name.endswith(".woff2"):
        return [] if data.startswith(WOFF2_MAGIC) else [f"{name}: não é uma fonte WOFF2"]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{name}: não é UTF-8"]
    if "\r" in text or not text.endswith("\n"):
        return [f"{name}: fim de linha diferente de LF"]
    return []


def artifact_problems(directory: Path) -> list[str]:
    """Motivos para recusar o artifact; lista vazia quando ele pode ser aplicado."""
    names = {entry.name for entry in directory.iterdir()} if directory.is_dir() else set()
    if DELETED not in names or not names <= {FILES, DELETED}:
        return [f"o artifact precisa ter {DELETED} e, além dele, só a pasta {FILES}/; tem {sorted(names)}"]
    files, problems = _artifact_files(directory)
    total = 0
    for name, path in files:
        if not allowed(name):
            problems.append(f"{name}: caminho que o build do frontend não gera")
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            problems.append(f"{name}: maior que {MAX_FILE_BYTES} bytes")
            continue
        problems += _content_problems(name, path.read_bytes())
    if total > MAX_TOTAL_BYTES:
        problems.append(f"o artifact passa de {MAX_TOTAL_BYTES} bytes")
    deleted_path = directory / DELETED
    if deleted_path.is_symlink() or not deleted_path.is_file():
        return [*problems, f"{DELETED}: não é um arquivo regular"]
    try:
        deleted = deleted_path.read_bytes().decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return [*problems, f"{DELETED}: não é UTF-8"]
    written = {name for name, _ in files}
    seen: set[str] = set()
    for number, name in enumerate(deleted, 1):
        if not allowed(name):
            problems.append(f"{DELETED}:{number}: caminho que o build do frontend não gera")
        elif name in seen or name in written:
            problems.append(f"{DELETED}:{number}: {name} repetido")
        seen.add(name)
    if not written and not seen:
        problems.append("o artifact não muda nada")
    return problems


def check_artifact(directory: Path) -> int:
    problems = artifact_problems(directory)
    for problem in problems:
        print(f"::error::{problem}")
    if not problems:
        print("Assets do artifact válidos.")
    return 1 if problems else 0


def apply(directory: Path, root: Path) -> int:
    """Aplica um artifact já validado ao checkout ``root`` (revalida antes de escrever)."""
    if check_artifact(directory):
        return 1
    assets = root / ASSETS
    if assets.is_symlink() or not assets.is_dir():
        print(f"::error::{ASSETS} não é uma pasta no checkout", file=sys.stderr)
        return 1
    files, _ = _artifact_files(directory)
    for name, source in files:
        target = assets / name
        for parent in reversed(target.relative_to(assets).parents):
            if (assets / parent).is_symlink():
                print(f"::error::{name}: caminho com link simbólico no checkout", file=sys.stderr)
                return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        shutil.copyfile(source, target)
    for name in (directory / DELETED).read_text(encoding="utf-8").splitlines():
        target = assets / name
        if target.is_symlink() or target.is_file():
            target.unlink()
    print(f"{len(files)} arquivo(s) gravado(s) em {ASSETS}.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # console do Windows em cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "collect":
        return collect(Path(args[1]))
    if len(args) == 2 and args[0] == "check-artifact":
        return check_artifact(Path(args[1]))
    if len(args) == 3 and args[0] == "apply":
        return apply(Path(args[1]), Path(args[2]))
    print("uso: dependabot_assets.py collect OUT | check-artifact DIR | apply DIR ROOT", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
