#!/bin/sh
# Build both deliverables from the Mac:
#   dist/APCheck.exe      Windows x64, no console window
#   dist/APCheck-mac.zip  macOS universal (Apple Silicon + Intel), double-click runs in Terminal
set -e
cd "$(dirname "$0")"
VER=${1:-0.1.0}
LD="-s -w -X main.version=$VER"
go test ./...
GOOS=windows GOARCH=amd64 go build -trimpath -ldflags "-H=windowsgui $LD" -o dist/APCheck.exe .
GOOS=darwin GOARCH=arm64 go build -trimpath -ldflags "$LD" -o dist/.apcheck-arm64 .
GOOS=darwin GOARCH=amd64 go build -trimpath -ldflags "$LD" -o dist/.apcheck-amd64 .
lipo -create -output dist/APCheck dist/.apcheck-arm64 dist/.apcheck-amd64
rm dist/.apcheck-arm64 dist/.apcheck-amd64
codesign -s - -f dist/APCheck            # ad-hoc: Apple Silicon refuses to run unsigned code
rm -f dist/APCheck-mac.zip
ditto -c -k dist/APCheck dist/APCheck-mac.zip   # ditto keeps the executable bit
ls -la dist/
