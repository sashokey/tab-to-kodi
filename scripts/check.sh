set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
output="$(cd "$1" && pwd)"
scratch="$(mktemp -d "$output/check.XXXXXXXX")"
app="$output/Tab to Kodi.app"

cd "$root"
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null
export CLANG_MODULE_CACHE_PATH="$scratch/cache"
./node_modules/.bin/tsc -p tsconfig.web.json --noEmit
./node_modules/.bin/tsc -p tsconfig.tests.json --noEmit
node scripts/check-types.mts frontend/app.ts tests/test_controls.ts scripts/check-types.mts
xcrun swiftc -swift-version 5 native/Runtime.swift native/BackendProcess.swift native/ControlMenu.swift tests/LauncherTests.swift \
    -o "$scratch/launcher-tests"
"$scratch/launcher-tests"

bash scripts/build-app.sh "$output"
bash scripts/verify-app.sh "$app"
PYTHONPATH="$root/backend" TAB_TO_KODI_BACKEND="$app/Contents/Resources/backend" \
    python3 -B -m unittest discover -s tests -v
./node_modules/.bin/tsc -p tsconfig.tests.json --outDir "$scratch/types"
TAB_TO_KODI_WEB_JS="$app/Contents/Resources/backend/app.js" node --test "$scratch/types/tests/test_controls.js"

version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw -expect string "$app/Contents/Info.plist")"
archive="$output/Tab-to-Kodi-$version.zip"
appextract="$scratch/verify"
mkdir -p "$appextract"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$app" "$archive"
/usr/bin/ditto -x -k "$archive" "$appextract"
bash scripts/verify-app.sh "$appextract/Tab to Kodi.app"
