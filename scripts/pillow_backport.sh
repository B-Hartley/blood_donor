#!/usr/bin/env bash
# Temporary CI-only backport of python-pillow/Pillow#10641 for HA 2026.12.3.
# Remove once the HA pin includes the upstream fix. Never edit a HA installation.
set -euo pipefail
mode=${1:-verify}
[[ "$mode" == install || "$mode" == verify ]] || exit 2
target=$(python - <<'PY'
import sys
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path

if sys.prefix == sys.base_prefix or version("homeassistant") != "2026.12.3" or version("pillow") != "13.0.0":
    raise SystemExit("Expected an isolated HA 2026.12.3 venv with Pillow 13.0.0")
path = Path(find_spec("PIL._imagingmath").origin).resolve()
if not path.is_relative_to(Path(sys.prefix).resolve()) or path.suffix != ".so":
    raise SystemExit("Unexpected Pillow extension path")
print(path)
PY
)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
curl --fail --silent --show-error --location --retry 3 --proto '=https' \
    https://files.pythonhosted.org/packages/source/p/pillow/pillow-13.0.0.tar.gz -o pillow.tar.gz
echo 'cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510  pillow.tar.gz' | sha256sum -c -
tar -xzf pillow.tar.gz --strip-components=1 pillow-13.0.0/src
# Apply only the ImageMath C hunk from upstream f1d7ae17507a9131ee5f7599dd045a6ef4d40e08.
patch --batch --fuzz=0 src/_imagingmath.c <<'PATCH'
@@ -83,11 +83,13 @@
  * PyFPE_END_PROTECT(result)
  */
 
-#define DIV_I(type, v1, v2) ((v2) != 0) ? (v1) / (v2) : 0
-#define DIV_F(type, v1, v2) ((v2) != 0.0F) ? (v1) / (v2) : 0.0F
+/* Handle potential overflow of INT32_MIN / -1 */
+#define DIV_I(type, v1, v2) \
+    ((v2) == 0) ? 0 : ((v2) == -1 && (v1) == INT32_MIN) ? INT32_MIN : (v1) / (v2)
+#define DIV_F(type, v1, v2) ((v2) == 0.0F) ? 0.0F : (v1) / (v2)
 
-#define MOD_I(type, v1, v2) ((v2) != 0) ? (v1) % (v2) : 0
-#define MOD_F(type, v1, v2) ((v2) != 0.0F) ? fmod((v1), (v2)) : 0.0F
+#define MOD_I(type, v1, v2) ((v2) == 0 || (v2) == -1) ? 0 : (v1) % (v2)
+#define MOD_F(type, v1, v2) ((v2) == 0.0F) ? 0.0F : fmod((v1), (v2))
 
 static int
 powi(int x, int y) {
PATCH
echo 'd697d3af7939a965bd9d1d8778b4e5a65d9393cbaa9b74f8146e1f6a3de7d1dc  src/_imagingmath.c' | sha256sum -c -
cc -O2 -fPIC -shared -I"$(python -c 'import sysconfig; print(sysconfig.get_path("include"))')" \
    src/_imagingmath.c -lm -o patched.so
if [[ "$mode" == install ]]; then
    install -m 755 patched.so "$target"
fi
# Independent rebuild at audit time. A stock or changed module must fail.
cmp patched.so "$target"
python -c 'from PIL import ImageMath, _imagingmath; print(_imagingmath.__file__)'
