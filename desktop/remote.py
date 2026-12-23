"""Scripts for the Linux server. Run each one through the stdin of ``ssh ... sh -s``."""

import re
import shlex

REMOTE = ".local/share/tmux-image-paste"
# Non-interactive SSH commands skip .zshrc/.bashrc, where Nix and Homebrew usually set PATH.
REMOTE_PATH = (
    'export PATH="$PATH:$HOME/.nix-profile/bin:/etc/profiles/per-user/$USER/bin'
    ":/run/current-system/sw/bin:/nix/var/nix/profiles/default/bin"
    ':/home/linuxbrew/.linuxbrew/bin:$HOME/.local/bin:/usr/local/bin"'
)
PROBE_KEYS = ("os", "arch", "tmux", "machine_id", "uid", "version", "f12")
OTHER_KEYS = ("upload", "removed")

COMMON = f"""base="$HOME/{REMOTE}"
line='source-file ~/{REMOTE}/tmux.conf'
umask 077
"""
# The lock is closed for tmux (9>&-) so a server it starts cannot keep it.
LOCK = """mkdir -p "$base"
chmod 700 "$base"
if command -v flock >/dev/null; then
    exec 9>"$base/lock"
    flock -w 60 9 || { echo '다른 PC의 설치가 끝나지 않았습니다. 잠시 후 다시 시도하세요.' >&2; exit 1; }
fi
"""


def _script(body):
    # Reading everything before running it means a dropped connection executes nothing,
    # and no command can consume the rest of the script from stdin.
    return f"{REMOTE_PATH}\nmain() {{\nset -eu\n{COMMON}{body}}}\nmain </dev/null\n"


def _client(client_id):
    if not re.fullmatch(r"[0-9a-f]{32}", client_id):
        raise ValueError("PC ID 형식이 잘못되었습니다.")
    return f'client="$base/clients/{client_id}"\n'


def probe_script():
    """``f12`` holds the current binding only when it belongs to something else."""
    return _script(f"""printf '\\nos=%s\\n' "$(uname -s)"
printf 'arch=%s\\n' "$(uname -m)"
printf 'tmux=%s\\n' "$(command -v tmux || true)"
id=$(cat /etc/machine-id 2>/dev/null || cat /var/lib/dbus/machine-id 2>/dev/null || true)
printf 'machine_id=%s\\n' "$id"
printf 'uid=%s\\n' "$(id -u)"
printf 'version=%s\\n' "$(cat "$base/version" 2>/dev/null || true)"
f12=$(tmux list-keys -T root 2>/dev/null | grep -e '-T root  *F12 ' | head -n 1 || true)
case "$f12" in *'{REMOTE}/tmux-image-paste'*) f12= ;; esac
printf 'f12=%s\\n' "$f12"
""")


def parse_probe(text):
    """Also reads the key=value output of the other scripts. Missing probe keys are empty."""
    result = dict.fromkeys(PROBE_KEYS, "")
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        # The last value wins because a login banner always comes first.
        if separator and key in PROBE_KEYS + OTHER_KEYS:
            result[key] = value.strip()
    return result


def prepare_script():
    """Upload ``cc-clip`` (for the server's CPU), ``tmux-image-paste`` and ``tmux.conf`` there."""
    return _script("""mkdir -p "$base"
find "$base" -maxdepth 1 -name 'upload.*' -mtime +0 -exec rm -rf {} + 2>/dev/null || true
printf '\\nupload=%s\\n' "$(mktemp -d "$base/upload.XXXXXX")"
""")


def install_script(version, upload):
    """Prints ``version=`` with the version in place, which may be newer than requested."""
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        raise ValueError("버전 형식이 잘못되었습니다.")
    return _script(f"""upload={shlex.quote(upload)}
version={version}
case "$upload" in "$base"/upload.*) ;; *) echo '업로드 폴더가 잘못되었습니다.' >&2; exit 1 ;; esac
trap 'rm -rf "$upload"' EXIT
{LOCK}
older() {{
    a=$1. b=$2.
    for _ in 1 2 3 4; do
        x=${{a%%.*}} y=${{b%%.*}} a=${{a#*.}} b=${{b#*.}}
        if [ "${{x:-0}}" -lt "${{y:-0}}" ]; then return 0; fi
        if [ "${{x:-0}}" -gt "${{y:-0}}" ]; then return 1; fi
    done
    return 1
}}
installed=$(head -n 1 "$base/version" 2>/dev/null | tr -cd '0-9.' || true)
if [ -n "$installed" ] && [ -s "$base/cc-clip" ] && older "$version" "$installed"; then
    version=$installed
else
    for name in cc-clip tmux-image-paste tmux.conf; do
        [ -s "$upload/$name" ] || {{ echo "업로드한 파일이 없습니다: $name" >&2; exit 1; }}
    done
    chmod 700 "$upload/cc-clip" "$upload/tmux-image-paste"
    for name in cc-clip tmux-image-paste tmux.conf; do mv -f "$upload/$name" "$base/$name"; done
    printf '%s\\n' "$version" > "$base/version"
fi
# Left by v0.2.1, which had one port and token for the whole account.
rm -rf "$base/state" "$base/port" "$base/rc-path" "$base/cc-clip.new"

rc="$HOME/.tmux.conf"
xdg="${{XDG_CONFIG_HOME:-$HOME/.config}}/tmux/tmux.conf"
if [ ! -e "$rc" ] && [ -f "$xdg" ]; then rc="$xdg"; fi
# Oh my tmux! forbids editing its main file; customizations belong in the .local copy.
if grep -qF 'Oh my tmux!' "$rc" 2>/dev/null; then rc="$rc.local"; fi
if ! grep -Fqx "$line" "$rc" 2>/dev/null; then
    if [ -e "$rc" ] && [ ! -w "$rc" ]; then
        echo "tmux 설정 파일을 수정할 수 없습니다. $rc 에 다음 줄을 직접 추가하세요: $line" >&2
        exit 1
    fi
    touch "$rc"
    cp -p "$rc" "$base/tmux.conf.before"
    if head -n 1 "$rc" | grep -q '^# : <<'; then
        # The end of this file is also run as a shell script, so insert after its first line.
        {{ head -n 1 "$rc"; printf '%s\\n' "$line"; tail -n +2 "$rc"; }} > "$base/tmux.conf.new"
        cat "$base/tmux.conf.new" > "$rc"
        rm -f "$base/tmux.conf.new"
    else
        printf '\\n%s\\n' "$line" >> "$rc"
    fi
fi
if tmux list-sessions >/dev/null 2>&1 9>&-; then tmux source-file "$base/tmux.conf" >&2 9>&-; fi
printf '\\nversion=%s\\n' "$version"
""")


def register_script(client_id, name, port, token):
    if not 1024 <= int(port) <= 65535:
        raise ValueError("터널 포트는 1024–65535 범위여야 합니다.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        raise ValueError("token 형식이 잘못되었습니다.")
    name = " ".join("".join(c if c.isprintable() else " " for c in name).split())[:100]
    # printf is a shell builtin, so the token never appears in a process list.
    return _script(f"""{_client(client_id)}{LOCK}
mkdir -p "$client"
put() {{ printf '%s\\n' "$2" > "$client/.$1.new"; mv -f "$client/.$1.new" "$client/$1"; }}
ip=${{SSH_CONNECTION:-}}
put name {shlex.quote(name)}
put ip "${{ip%% *}}"
put port {int(port)}
put session.token {shlex.quote(token)}
""")


def check_script(client_id):
    """Succeeds only if the tunnel ends at the PC that knows this client's token."""
    return _script(f"""{_client(client_id)}[ -s "$client/port" ] && [ -s "$client/session.token" ] || exit 1
answer=$(CC_CLIP_TOKEN_DIR="$client" "$base/cc-clip" tunnel probe-identity --port "$(cat "$client/port")")
case "$answer" in *cc-clip-identity:ok:*) ;; *) exit 1 ;; esac
""")


def uninstall_script(client_id):
    return _script(f"""{_client(client_id)}{LOCK}
rm -rf "$client"
for other in "$base"/clients/*/; do
    if [ -d "$other" ]; then printf '\\nremoved=client\\n'; exit 0; fi
done
xdg="${{XDG_CONFIG_HOME:-$HOME/.config}}/tmux/tmux.conf"
for rc in "$HOME/.tmux.conf" "$HOME/.tmux.conf.local" "$xdg" "$xdg.local"; do
    grep -Fqx "$line" "$rc" 2>/dev/null || continue
    # grep exits with 1 when nothing else is in the file; more means a real failure.
    status=0
    grep -Fvx "$line" "$rc" > "$base/tmux.conf.new" || status=$?
    [ "$status" -le 1 ] || exit "$status"
    cat "$base/tmux.conf.new" > "$rc"
done
if tmux list-sessions >/dev/null 2>&1 9>&-; then
    for binding in 'root F12' 'prefix v'; do
        table=${{binding% *}} key=${{binding#* }}
        if tmux list-keys -T "$table" 2>/dev/null 9>&- | grep -e "-T $table  *$key " |
            grep -qF '{REMOTE}/tmux-image-paste'; then
            tmux unbind-key -T "$table" "$key" 9>&-
        fi
    done
fi
rm -rf "$base"
printf '\\nremoved=all\\n'
""")
