#!/data/data/com.termux/files/usr/bin/bash
# Установка выгрузки ЕМИАС в Termux. Повторный запуск обновляет скрипт.
# Запуск: bash /sdcard/vkshare/EMIAS/termux/termux-setup.sh
set -euo pipefail
SOURCE="$(cd "$(dirname "$0")" && pwd)"

command -v python >/dev/null || pkg install -y python

for file in rish rish_shizuku.dex; do
    if [ -f "$SOURCE/$file" ]; then
        rm -f "$PREFIX/bin/$file"
        cp "$SOURCE/$file" "$PREFIX/bin/$file"
    fi
    [ -f "$PREFIX/bin/$file" ] || { echo "Нет $file: экспортируйте его из Shizuku в $SOURCE"; exit 1; }
done
chmod +x "$PREFIX/bin/rish"
chmod 400 "$PREFIX/bin/rish_shizuku.dex"

mkdir -p "$HOME/emias" "$HOME/.shortcuts"
cp "$SOURCE/export.py" "$HOME/emias/export.py"

cat > "$PREFIX/bin/emias" <<'WRAPPER'
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
trap termux-wake-unlock EXIT
[ $# -gt 0 ] || set -- all
python -u "$HOME/emias/export.py" "$@" 2>&1 | tee -i /sdcard/vkshare/EMIAS/termux/log.txt
WRAPPER
chmod +x "$PREFIX/bin/emias"

for section in visits analyses all; do
    printf '#!/data/data/com.termux/files/usr/bin/bash\nemias %s\nread -p "Enter - закрыть"\n' "$section" > "$HOME/.shortcuts/emias-$section"
    chmod +x "$HOME/.shortcuts/emias-$section"
done
echo "Готово. Команды: emias, emias visits, emias analyses 3"
