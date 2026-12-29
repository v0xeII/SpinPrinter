# Как выпускать релиз SpinPrinter

Релиз — это **тег `vX.Y.Z` на коммите из `main`**, в котором все файлы говорят `X.Y.Z`.
Из этого тега берутся все три части принтера, поэтому они всегда одной версии:

| что | откуда |
|---|---|
| прошивка платы на [странице флешера](https://v0xeii.github.io/SpinPrinter/flasher/) | CI собирает **последний** тег `v*` (не `main`) |
| `firmware-vX.Y.Z-merged.bin` на странице релиза | CI собирает этот тег |
| Установщик Raspberry Pi (`controller/get.sh`) | скачивает последний релиз |

## Совместимость с Raspberry Pi до 0.8.11 включительно

Старая служба запрашивает `get.sh` в целевом теге по тому же пути, что и в `v0.8.10`.
Если по этому пути в новом теге нет файла, прошивка платы может обновиться, а служба
останется прежней.

Для поддержки таких принтеров в релизном коммите нужна копия `controller/get.sh`.
В следующем коммите её можно убрать из `main`. Тег сохранит копию. Повторяйте этот
шаг, пока поддерживаете прямое обновление с этих версий. Принтер может пропустить
промежуточный релиз.

Новая служба запрашивает `controller/get.sh`. Установщик из `main` понимает обе
структуры архива. Если тег уже опубликован без копии, на старой Raspberry Pi
один раз выполните [команду установки по SSH](INSTALL.ru.md#2-подготовить-raspberry-pi).

## Шаги

Если вы меняли `controller/web/index.html`, сначала выполните `python3 firmware/tools/embed_web.py`
с параметром `--best` и сохраните `firmware/board/web_page.h` в том же коммите. Команды ниже берут старый путь
к установщику из тега `v0.8.10`. Если этого тега нет локально, скачайте его командой
`git fetch origin tag v0.8.10`.

```bash
set -e
git checkout main && git pull
python3 dev/version.py 0.8.15         # пример номера следующего релиза
python3 firmware/tools/embed_web.py --check
python3 -m unittest discover tests
python3 dev/selftest.py
legacy=$(git ls-tree -r --name-only v0.8.10 | grep '/get[.]sh$')
test -n "$legacy" && test ! -e "$legacy" || exit 1
install -D -m 755 controller/get.sh "$legacy"
git add "$legacy"
git commit -am "Version 0.8.15"
git tag v0.8.15
git rm -- "$legacy"
git commit -m "Keep the legacy update path only in the release tag"
git push origin main
git push origin v0.8.15
```

Дальше всё делает CI (`.github/workflows/firmware.yml`):

1. проверяет, что коммит тега входит в историю `main` и что версии совпадают;
2. собирает прошивку и оба профиля распиновки. Публикует `firmware-vX.Y.Z-merged.bin`,
   копию под прежним именем для старых служб и комплект `SpinPrinter-X.Y.Z-Windows.zip`.
   Описание берётся из `docs/releases/vX.Y.Z.md`, если такой файл есть.
3. перезапускает себя на `main`, и страница флешера начинает прошивать новую версию.

Если поменялась распиновка, в том же релизе должны быть `config.h`, `docs/wiring*.svg`,
`docs/INSTALL*.md` и `firmware/README*.md`: флешер показывает схему из того же тега.

## Чего не делать

- Не ставить тег на ветку, которая не влита в `main` (так вышло с первым v0.8.1).
- Не переписывать историю `main` после того, как на неё поставлены теги: теги останутся на
  старых коммитах. Если всё же пришлось — перевесить теги на новые коммиты с тем же деревом
  (`git rev-parse <старый>^{tree}` = `git rev-parse <новый>^{tree}`) и `git push --force origin <тег>`.
- Не коммитить `flasher/fw/*.bin`: их собирает CI. Чтобы попробовать флешер у себя:
  `bash firmware/tools/update_flasher.sh`.
