set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
output="$(cd "$1" && pwd)"
app="$output/Tab to Kodi.app"
scratch="$(mktemp -d "$output/build.XXXXXXXX")"

if test -e "$app"; then
    printf '%s\n' "The output already contains Tab to Kodi.app. Choose an empty output directory." >&2
    exit 1
fi

export CLANG_MODULE_CACHE_PATH="$scratch/cache"
mkdir -p "$scratch/AppIcon.iconset" "$scratch/package/Contents/MacOS" "$scratch/package/Contents/Resources/backend"
cd "$root"
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw -expect string native/Info.plist)"
if [[ ! "$version" =~ ^1\.[1-9][0-9]*\.[1-9][0-9]*$ ]]; then
    printf '%s\n' 'The source bundle version must use 1.R.B with positive R and B.' >&2
    exit 1
fi

xcrun swiftc -swift-version 5 -target arm64-apple-macosx13.0 -O \
    native/Runtime.swift native/BackendProcess.swift native/ControlMenu.swift native/MenuApp.swift native/IconArtwork.swift \
    -o "$scratch/package/Contents/MacOS/TabToKodi"
xcrun swiftc -swift-version 5 -O native/IconArtwork.swift scripts/RenderIcon.swift -o "$scratch/render-icon"
"$scratch/render-icon" "$scratch/AppIcon.iconset"
/usr/bin/iconutil -c icns "$scratch/AppIcon.iconset" -o "$scratch/package/Contents/Resources/AppIcon.icns"

cp native/Info.plist "$scratch/package/Contents/Info.plist"
/usr/bin/plutil -insert CFBundleVersion -string "$version" "$scratch/package/Contents/Info.plist"
cp backend/*.py backend/index.html "$scratch/package/Contents/Resources/backend/"
./node_modules/.bin/tsc -p tsconfig.web.json --outFile "$scratch/package/Contents/Resources/backend/app.js"
cp "$scratch/AppIcon.iconset/icon_32x32.png" "$scratch/package/Contents/Resources/backend/favicon.png"
mv "$scratch/package" "$app"
/usr/bin/codesign --force --sign - "$app"
