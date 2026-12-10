set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
app="$1"
plist="$app/Contents/Info.plist"
test -x "$app/Contents/MacOS/TabToKodi"
test -s "$app/Contents/Resources/AppIcon.icns"
test -f "$app/Contents/Resources/backend/tab_to_kodi.py"
test -f "$app/Contents/Resources/backend/index.html"
test -s "$app/Contents/Resources/backend/app.js"
test -s "$app/Contents/Resources/backend/favicon.png"
test -f "$app/Contents/Resources/backend/sessions.py"
test -z "$(find "$app" -type f \( -name ffmpeg -o -name ffprobe -o -name python3 \) -print)"
/usr/bin/plutil -lint "$plist"
app_version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw -expect string "$plist")"
build_version="$(/usr/bin/plutil -extract CFBundleVersion raw -expect string "$plist")"
if [[ ! "$app_version" =~ ^1\.[1-9][0-9]*\.[1-9][0-9]*$ || "$app_version" != "$build_version" ]]; then
    printf '%s\n' 'Both bundle version fields must contain the same 1.R.B version.' >&2
    exit 1
fi
expected_version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw -expect string "$root/native/Info.plist")"
if [[ "$app_version" != "$expected_version" ]]; then
    printf '%s\n' 'The bundle must match the version configured in native/Info.plist.' >&2
    exit 1
fi
test "$(/usr/bin/plutil -extract LSUIElement raw "$plist")" = true
test "$(/usr/bin/plutil -extract LSMinimumSystemVersion raw "$plist")" = 13.0
test "$(/usr/bin/lipo -archs "$app/Contents/MacOS/TabToKodi")" = arm64
/usr/bin/codesign --verify --deep --strict "$app"
