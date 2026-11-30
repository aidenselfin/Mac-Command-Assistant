#!/bin/zsh
# 처음 받은 사람이 한 번 실행하는 설치: ./setup.sh   (앱을 띄우지 않고 준비만: ./setup.sh --no-launch)
set -eu
cd -- "${0:A:h}"
fail() { print -u2 -- "✗ $1"; exit 1; }

[[ "$(uname)" == Darwin ]] || fail "macOS에서만 실행됩니다."
(( ${$(sw_vers -productVersion)%%.*} >= 15 )) || fail "macOS 15 이상이 필요합니다."
command -v swift >/dev/null || fail "Swift가 없습니다. App Store에서 Xcode를 설치하고 한 번 여세요."
(( ${${$(swift --version 2>/dev/null | grep -oE 'Swift version [0-9]+' | head -1)##* }:-0} >= 6 )) || fail "Swift 6 이상이 필요합니다(Xcode 16 이상)."
command -v npm >/dev/null || fail "Node.js가 없습니다. https://nodejs.org 에서 설치하세요."

print "• 파일 서버 설치"
npm ci --silent
[[ -f config.json ]] || { cp config.example.json config.json; print "• config.json 만듦"; }
mkdir -p .voice-action
KEYS=.voice-action/config.env
if [[ ! -f $KEYS ]]; then
    (umask 077; printf 'GROQ_API_KEY=\n' > $KEYS)
    print "• $KEYS 만듦"
fi
if ! grep -qE '^GROQ_API_KEY=.+' $KEYS; then
    print "\n마지막 단계: https://console.groq.com/keys 에서 키를 만들어"
    print "  $PWD/$KEYS 의 GROQ_API_KEY= 뒤에 붙여 넣고 ./setup.sh 를 다시 실행하세요."
    exit 0
fi
[[ "${1:-}" == --no-launch ]] && { print "✓ 준비됨"; exit 0; }
print "• 빌드·설치(처음에는 몇 분 걸립니다)"
exec ./native-preview/install-app.sh
