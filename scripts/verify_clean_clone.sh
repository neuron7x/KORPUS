#!/usr/bin/env bash
# Run the gates where the author's disk cannot help them.
#
# Four separate defects this session were invisible in the working tree and obvious in a
# clone of HEAD: a digest counting untracked files, a catalog citing 52 captures the commit
# did not carry, a manifest describing a file a parallel session had since rewritten, and a
# module budget red on a commit already pushed. Each one passed `make validate` here and
# failed there.
#
# The clone is cheap (`--no-local` copies objects, seconds) and it answers one question the
# working tree cannot: does the commit stand on its own.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-${TMPDIR:-/tmp}/korpus-clean-clone-$$}"
# `validate` alone leaves the tests out, and a fixture or test datum that exists only in
# the working tree would pass it. api-test is the cheapest target that reads those files.
# mutation stays out on purpose: eleven minutes per commit does not pay for itself here.
# Клон СПОЧАТКУ виробляє докази, потім їх перевіряє. `validate` містить
# `evidence-freshness`, а в свіжому клоні `var/` порожня — усі звіти ВІДСУТНІ, і гейт
# відмовляє правильно. Виміряно 03.09.2026: ця відмова була латентною, бо
# `verify-clean-clone` живе в `check-nightly`, який до цієї сесії не виконувався жодного
# разу. Питання, на яке відповідає клон, — «чи стоїть коміт САМ ПО СОБІ», і воно включає
# «чи вміє він виробити власні докази».
#
# `mutation` ТЕПЕР У НАБОРІ, і це зміна попереднього рішення. Причина не в тому, що
# одинадцять хвилин стали дешевшими: ланцюг замкнувся. `validate` містить
# `evidence-freshness`, той вимагає свіжого `operational-gate`, а той читає
# `var/mutation-report.json`. Виключити мутацію означало б лишити клон падати на
# відсутньому звіті — тобто мати ціль, яка не може пройти ніколи.
#
# Ціна прийнятна саме тут: `verify-clean-clone` живе в `check-nightly`, лані, який і
# створений для дорогого за побудовою. У `check` цього набору немає.
TARGETS="${GATES:-eval migration-gate scale mutation operational-gate validate api-test}"

prepare_canonical_branch() {
  local branch local_ref source_ref canonical_commit clone_commit
  # Read the declaration committed in the cloned candidate.
  branch="$(python3 -I -B - "$TARGET" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "scripts"))
from canonical_declaration import canonical_branch

branch = canonical_branch(root)
if "\0" in branch or "\n" in branch:
    sys.exit("FAIL: invalid declared canonical branch")
print(branch)
PY
  )" || return 1
  if [ "$(git -C "$TARGET" check-ref-format --branch "$branch" 2>/dev/null)" != "$branch" ]; then
    echo "FAIL: invalid declared canonical branch" >&2
    return 1
  fi

  local_ref="refs/heads/$branch"
  source_ref="$local_ref"
  if ! canonical_commit="$(git -C "$ROOT" show-ref --verify --hash "$source_ref" 2>/dev/null)"; then
    # A topic-only source can carry the canonical commit as an origin-tracking ref.
    source_ref="refs/remotes/origin/$branch"
    canonical_commit="$(git -C "$ROOT" show-ref --verify --hash "$source_ref" 2>/dev/null)" || {
      echo "FAIL: declared canonical branch has no source ref: $branch" >&2
      return 1
    }
  fi
  if [ "$(git -C "$ROOT" cat-file -t "$canonical_commit")" != commit ]; then
    echo "FAIL: declared canonical branch must point to a commit: $source_ref" >&2
    return 1
  fi

  if clone_commit="$(git -C "$TARGET" show-ref --verify --hash "$local_ref" 2>/dev/null)"; then
    if [ "$clone_commit" != "$canonical_commit" ]; then
      echo "FAIL: cloned canonical branch differs from source ref: $source_ref" >&2
      return 1
    fi
    return 0
  fi
  if ! git -C "$TARGET" cat-file -e "$canonical_commit^{commit}" 2>/dev/null; then
    git -C "$TARGET" fetch --quiet --no-tags "$ROOT" "$source_ref" || return 1
    if [ "$(git -C "$TARGET" rev-parse --verify FETCH_HEAD)" != "$canonical_commit" ]; then
      echo "FAIL: source canonical branch moved during fetch: $source_ref" >&2
      return 1
    fi
  fi
  git -C "$TARGET" update-ref "$local_ref" "$canonical_commit" ""
}

candidate="$(git -C "$ROOT" rev-parse --verify HEAD)"
rm -rf "$TARGET"
git clone --quiet --no-local "$ROOT" "$TARGET"
# The virtualenv is not in the commit and does not need to be: it is the interpreter, not
# the artefact under test.
ln -s "$ROOT/apps/api/.venv" "$TARGET/apps/api/.venv"

COMMIT="$(git -C "$TARGET" rev-parse --verify HEAD)"
echo "clean clone of ${COMMIT:0:8} at $TARGET"
started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
status=0
if [ "$COMMIT" != "$candidate" ]; then
  echo "FAIL: source HEAD changed during clone" >&2
  status=1
elif prepare_canonical_branch; then
  make -C "$TARGET" $TARGETS || status=$?
  if [ "$(git -C "$TARGET" rev-parse --verify HEAD)" != "$COMMIT" ]; then
    echo "FAIL: cloned HEAD changed during verification" >&2
    status=1
  fi
else
  status=1
fi

# Звіт пишеться ЗАВЖДИ, і в цьому весь сенс. Вимір, чий результат нікуди не лягає, не є
# виміром: споживач читає файл від попереднього прогону й не має способу дізнатись, що
# вимір узагалі був. Той самий клас щойно знайдено в `gate-liveness`, який писав звіт
# лише за наявності `OUT=`.
REPORT="${CLEAN_CLONE_REPORT:-$ROOT/var/clean-clone.json}"
mkdir -p "$(dirname "$REPORT")"
cat > "$REPORT" <<JSON
{
  "schema": "korpus.clean-clone.v1",
  "status": "$([ "$status" -eq 0 ] && echo PASS || echo FAIL)",
  "commit": "$COMMIT",
  "targets": "$TARGETS",
  "exit_code": $status,
  "started_at": "$started",
  "finished_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "interpretation": "Клон HEAD без робочого дерева. Відповідає на питання, якого робоче дерево поставити не може: чи стоїть коміт сам по собі. Набір цілей названий у полі targets і лише там — речення про нього в цьому рядку розійшлося б із ним мовчки (сталося 03.09.2026)."
}
JSON

if [ "$status" -ne 0 ]; then
  echo "FAIL: clean clone verification failed for ${COMMIT:0:8}" >&2
fi
exit "$status"
